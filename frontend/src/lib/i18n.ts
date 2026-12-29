/**
 * Client-side language state, account sync, and lossless DOM translation runtime.
 *
 * Norwegian Bokmål (`nb`) is the default: when active, zero English bundles are
 * downloaded and no DOM observer runs. Switching to English (`en`) dynamically
 * imports the shared English bundle plus only the translation chunk for the
 * current route, translates static markup, attributes, `<title>`, and live DOM
 * mutations, and restores every original Norwegian node losslessly on switch-back.
 */

import { reportUnexpectedError, reportUntranslatedUi } from './clienterrors';
import { detectSystemAlertSlot, looksLikeUntranslatedNorwegian } from './i18n/audit';
import type { AppLanguage, TranslationBundle } from './i18n/types';
import { safeLocalStorage as safeStorage } from './storage';

export type { AppLanguage, TranslationBundle } from './i18n/types';

export const LANG_STORAGE_KEY = 'myntos.lang';
export const LANG_EVENT = 'myntos:language';

const TRANSLATABLE_ATTRS = ['placeholder', 'aria-label', 'title', 'alt', 'data-label'] as const;
const SKIP_TAGS = new Set([
  'SCRIPT',
  'STYLE',
  'NOSCRIPT',
  'CODE',
  'PRE',
  'KBD',
  'SAMP',
  'VAR',
  'TEXTAREA',
]);

let activeBundle: TranslationBundle | null = null;
let loadedPathname: string | null = null;
let loadingPathname: string | null = null;
let loadPromise: Promise<TranslationBundle> | null = null;
let observer: MutationObserver | null = null;
let applying = false;
let originalDocTitle: string | null = null;
let translatedDocTitle: string | null = null;

const originalTextNodes = new WeakMap<Text, string>();
const translatedTextNodes = new WeakMap<Text, string>();
const originalAttrs = new WeakMap<Element, Map<string, string>>();
const translatedAttrs = new WeakMap<Element, Map<string, string>>();
const boundLangToggleButtons = new WeakSet<HTMLButtonElement>();

function readStoredLanguage(): AppLanguage | null {
  try {
    const stored = safeStorage()?.getItem(LANG_STORAGE_KEY);
    return stored === 'en' || stored === 'nb' ? stored : null;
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
  return readStoredLanguage() ?? 'nb';
}

export function isEnglish(): boolean {
  return currentLanguage() === 'en';
}

/** BCP-47 locale for `Intl.NumberFormat` / `Intl.DateTimeFormat`. */
export function currentLocale(): 'nb-NO' | 'en-GB' {
  return isEnglish() ? 'en-GB' : 'nb-NO';
}

/** Choose inline copy based on the active UI language. */
export function t(nb: string, en: string): string {
  return isEnglish() ? en : nb;
}

/** Return the stored explicit browser choice, or null if the visitor never chose. */
export function storedLanguage(): AppLanguage | null {
  return readStoredLanguage();
}

/**
 * Attach `Accept-Language` matching the active UI language (`nb` or `en`).
 *
 * Sending `Accept-Language: nb` explicitly when Norwegian is active is
 * load-bearing: without it, browsers automatically attach the OS/browser
 * locale (commonly `en-US` on Norwegian machines), which caused the backend
 * to answer Norwegian UI pages with English API error messages and responses.
 * Both `nb` and `en` are CORS-safelisted values (Fetch spec), so setting the
 * header never triggers extra preflight OPTIONS requests.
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

/** Collapse internal runs of whitespace (matches Astro's lossless `compressHTML: true`). */
export function normalizeTextKey(text: string): string {
  return text.replace(/\s+/g, ' ').trim();
}

function lookupExact(dict: Readonly<Record<string, string>>, key: string): string | undefined {
  return Object.hasOwn(dict, key) ? dict[key] : undefined;
}

/**
 * Translate a single Norwegian string using the active English bundle (or a custom bundle).
 * Preserves leading and trailing whitespace so inline links and `<strong>` spacing stay exact.
 */
export function translateText(
  raw: string,
  bundle: TranslationBundle | null = isEnglish() ? activeBundle : null,
): string {
  if (!bundle || raw === '') return raw;
  const trimmedStart = raw.trimStart();
  if (trimmedStart === '') return raw;
  const body = trimmedStart.trimEnd();
  const lead = raw.slice(0, raw.length - trimmedStart.length);
  const trail = raw.slice(lead.length + body.length);

  const key = normalizeTextKey(body);
  const direct = lookupExact(bundle.exact, key);
  if (direct !== undefined) return `${lead}${direct}${trail}`;

  // Trailing punctuation fallback (e.g. "Kontonummer:" or "Laster …") in O(n)
  // without regex backtracking on long whitespace runs.
  const lastChar = key[key.length - 1];
  if (key.length > 1 && lastChar !== undefined) {
    let stem = '';
    let suffix = '';
    if (lastChar === ':' || lastChar === '!' || lastChar === '?') {
      stem = key.slice(0, -1).trim();
      suffix = lastChar;
    } else if (lastChar === '…' || lastChar === '→' || lastChar === '↗') {
      stem = key.slice(0, -1).trimEnd();
      suffix = key.slice(stem.length);
    }
    if (stem !== '') {
      const stemHit = lookupExact(bundle.exact, stem);
      if (stemHit !== undefined) return `${lead}${stemHit}${suffix}${trail}`;
    }
  }

  // Leading arrow fallback (e.g. "← Tilbake")
  if (key.startsWith('←') && key.length > 1) {
    const rest = key.slice(1).trimStart();
    if (rest !== '') {
      const prefix = key.slice(0, key.length - rest.length);
      const restHit = lookupExact(bundle.exact, rest);
      if (restHit !== undefined) return `${lead}${prefix}${restHit}${trail}`;
    }
  }

  if (bundle.patterns) {
    for (const rule of bundle.patterns) {
      if (rule.pattern.global || rule.pattern.sticky) rule.pattern.lastIndex = 0;
      if (rule.pattern.test(key)) {
        if (rule.pattern.global || rule.pattern.sticky) rule.pattern.lastIndex = 0;
        const replaced =
          typeof rule.replace === 'function'
            ? key.replace(rule.pattern, rule.replace)
            : key.replace(rule.pattern, rule.replace);
        // Reject greedy prefix matches that only translate a leading word and leave
        // untranslated Norwegian prose behind (e.g. "Share class 01 har ingen ...").
        if (replaced !== key && !looksLikeUntranslatedNorwegian(replaced)) {
          return `${lead}${replaced}${trail}`;
        }
      }
    }
  }

  return raw;
}

function isSkippedElement(el: Element | null, allowTextareaSelf = false): boolean {
  let cur: Element | null = el;
  while (cur !== null) {
    if (SKIP_TAGS.has(cur.tagName)) {
      if (!(allowTextareaSelf && cur === el && cur.tagName === 'TEXTAREA')) {
        return true;
      }
    }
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

function translateTextNode(node: Text, bundle: TranslationBundle): void {
  if (isSkippedElement(node.parentElement)) return;
  const current = node.nodeValue ?? '';
  if (current.trim() === '') return;

  // If this node was already translated by us and hasn't changed since, skip.
  if (translatedTextNodes.get(node) === current) return;

  const next = translateText(current, bundle);
  if (next !== current) {
    originalTextNodes.set(node, current);
    translatedTextNodes.set(node, next);
    node.nodeValue = next;
  } else {
    originalTextNodes.delete(node);
    translatedTextNodes.delete(node);
  }
  if (looksLikeUntranslatedNorwegian(next)) {
    const slot = detectSystemAlertSlot(node.parentElement);
    if (slot !== null) reportUntranslatedUi(slot);
  }
}

function restoreTextNode(node: Text): void {
  const original = originalTextNodes.get(node);
  const translated = translatedTextNodes.get(node);
  if (
    original !== undefined &&
    (translated === undefined || node.nodeValue === translated) &&
    node.nodeValue !== original
  ) {
    node.nodeValue = original;
  }
  originalTextNodes.delete(node);
  translatedTextNodes.delete(node);
}

function translateSingleAttr(
  el: Element,
  attr: string,
  value: string,
  bundle: TranslationBundle,
  apply: (next: string) => void,
): void {
  if (value.trim() === '') return;
  let tMap = translatedAttrs.get(el);
  if (tMap?.get(attr) === value) return;

  const next = translateText(value, bundle);
  if (next !== value) {
    let oMap = originalAttrs.get(el);
    if (!oMap) {
      oMap = new Map();
      originalAttrs.set(el, oMap);
    }
    oMap.set(attr, value);
    if (!tMap) {
      tMap = new Map();
      translatedAttrs.set(el, tMap);
    }
    tMap.set(attr, next);
    apply(next);
  } else {
    originalAttrs.get(el)?.delete(attr);
    tMap?.delete(attr);
  }
}

function translateElementAttrs(el: Element, bundle: TranslationBundle): void {
  if (isSkippedElement(el, true)) return;
  for (const attr of TRANSLATABLE_ATTRS) {
    const value = el.getAttribute(attr);
    if (value !== null) {
      translateSingleAttr(el, attr, value, bundle, (next) => el.setAttribute(attr, next));
    }
  }
  if (el.tagName === 'OPTGROUP') {
    const labelValue = el.getAttribute('label');
    if (labelValue !== null) {
      translateSingleAttr(el, 'label', labelValue, bundle, (next) => el.setAttribute('label', next));
    }
  }
  if (el instanceof HTMLInputElement && (el.type === 'submit' || el.type === 'button')) {
    translateSingleAttr(el, 'value', el.value, bundle, (next) => {
      el.value = next;
    });
  }
}

function restoreElementAttrs(el: Element): void {
  const oMap = originalAttrs.get(el);
  if (!oMap) return;
  const tMap = translatedAttrs.get(el);
  for (const [attr, value] of oMap.entries()) {
    const translated = tMap?.get(attr);
    if (attr === 'value' && el instanceof HTMLInputElement) {
      if ((translated === undefined || el.value === translated) && el.value !== value) {
        el.value = value;
      }
    } else {
      const current = el.getAttribute(attr);
      if ((translated === undefined || current === translated) && current !== value) {
        el.setAttribute(attr, value);
      }
    }
  }
  originalAttrs.delete(el);
  translatedAttrs.delete(el);
}

/** Translate every text node and attribute inside `root` (works on Elements & DocumentFragments). */
export function translateSubtree(root: Node, bundle: TranslationBundle | null = activeBundle): void {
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
      if (isSkippedElement(el)) return;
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
        // Keep `<template>.content` pristine in Norwegian: `WeakMap` originals
        // are keyed by node identity and do not transfer across `cloneNode(true)`.
        // Cloned fragments are translated when mounted (explicitly or via the
        // MutationObserver) so toggling back to `nb` restores every cloned node.
        translateElementAttrs(current as Element, bundle);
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
        restoreElementAttrs(current as Element);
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
    if (applying || !activeBundle) return;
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
      observer?.takeRecords();
      applying = false;
    }
  });
  observer.observe(document.body, {
    childList: true,
    subtree: true,
    characterData: true,
    attributes: true,
    attributeFilter: [...TRANSLATABLE_ATTRS, 'label'],
  });
}

function updateDocumentTitle(lang: AppLanguage, bundle: TranslationBundle | null): void {
  if (typeof document === 'undefined') return;
  if (lang === 'en' && bundle) {
    if (originalDocTitle === null || (translatedDocTitle !== null && document.title !== translatedDocTitle)) {
      originalDocTitle = document.title;
    }
    const next = translateText(originalDocTitle, bundle);
    translatedDocTitle = next;
    document.title = next;
  } else {
    if (originalDocTitle !== null && (translatedDocTitle === null || document.title === translatedDocTitle)) {
      document.title = originalDocTitle;
    }
    originalDocTitle = null;
    translatedDocTitle = null;
  }
}

const API_LANG_LINK_SELECTOR =
  'a[href*="/api/v1/auth/"], a[href*="/api/v1/skatt/idporten/start"], a[href*="/lonn/kjoring"]';
const API_LANG_LINK_PATH =
  /(?:\/api\/v1\/auth\/[^/]+\/start|\/api\/v1\/skatt\/idporten\/start|\/lonn\/kjoring(?:er)?\/.+\/pdf)$/;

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
  // Keep cross-portal links in sync so subdomain navigation preserves English.
  const portalHosts = new Set(['timelister.myntos.no', 'ansatt.myntos.no']);
  for (const rawPortal of [
    import.meta.env.PUBLIC_TIMELISTER_BASE_URL,
    import.meta.env.PUBLIC_ANSATT_BASE_URL,
  ]) {
    if (!rawPortal) continue;
    try {
      portalHosts.add(new URL(rawPortal).hostname);
    } catch {
      // Ignore malformed build-time URL
    }
  }
  for (const link of document.querySelectorAll<HTMLAnchorElement>(
    'a[href*="timelister.myntos.no"], a[href*="ansatt.myntos.no"], a[data-timelister-link], a[data-ansatt-link]',
  )) {
    try {
      const url = new URL(link.href);
      if ((url.protocol !== 'https:' && url.protocol !== 'http:') || !portalHosts.has(url.hostname)) {
        continue;
      }
      if (lang === 'en') url.searchParams.set('lang', 'en');
      else url.searchParams.delete('lang');
      link.href = url.toString();
    } catch {
      // Ignore relative or malformed URLs
    }
  }
  // Keep direct API navigation links (OAuth/BankID, ID-porten, payslip PDFs)
  // carrying an explicit `lang=nb` or `lang=en` when toggled without reloading.
  for (const link of document.querySelectorAll<HTMLAnchorElement>(API_LANG_LINK_SELECTOR)) {
    try {
      const attrHref = typeof link.getAttribute === 'function' ? link.getAttribute('href') : null;
      const rawHref = attrHref ?? link.href;
      if (!rawHref) continue;
      const isRelative = rawHref.startsWith('/') && !rawHref.startsWith('//');
      const base =
        typeof window !== 'undefined' && window.location?.origin
          ? window.location.origin
          : 'https://myntos.no';
      const url = isRelative ? new URL(rawHref, base) : new URL(link.href || rawHref);
      if (url.protocol !== 'https:' && url.protocol !== 'http:') continue;
      if (!API_LANG_LINK_PATH.test(url.pathname)) continue;
      url.searchParams.set('lang', lang);
      link.href = isRelative ? `${url.pathname}${url.search}${url.hash}` : url.toString();
    } catch {
      // Ignore malformed URLs
    }
  }
}

function updateChromeLangAttributes(lang: AppLanguage): void {
  if (typeof document === 'undefined') return;
  const pathname = typeof window !== 'undefined' ? window.location?.pathname ?? '/' : '/';
  const isStaticEnglishPage = pathname === '/about/' || pathname === '/about';
  document.documentElement.dataset.lang = lang;
  document.documentElement.lang = lang === 'en' || isStaticEnglishPage ? 'en' : 'nb';
  for (const el of document.querySelectorAll<HTMLElement>(
    'header[lang], footer[lang], .skip-link[lang], dialog[lang], aside[lang], [data-favorites-bar][lang], [data-company-switched][lang], [data-test-company-banner][lang]',
  )) {
    el.lang = lang === 'en' ? 'en' : 'nb';
  }
}

async function loadEnglishBundleForCurrentPage(): Promise<TranslationBundle> {
  const pathname = typeof window !== 'undefined' ? window.location?.pathname ?? '/' : '/';
  if (activeBundle !== null && loadedPathname === pathname) return activeBundle;
  if (loadPromise !== null && loadingPathname === pathname) return loadPromise;

  loadingPathname = pathname;
  loadPromise = (async () => {
    const [{ EN_COMMON }, { loadRouteBundle }] = await Promise.all([
      import('./i18n/en/common'),
      import('./i18n/en/routes'),
    ]);
    const pageBundle =
      (await loadRouteBundle(pathname)) ??
      (typeof document !== 'undefined' &&
      typeof document.querySelector === 'function' &&
      document.querySelector('[data-not-found]') !== null
        ? await loadRouteBundle('/404/')
        : null);
    const merged: TranslationBundle = {
      exact: pageBundle ? { ...EN_COMMON.exact, ...pageBundle.exact } : EN_COMMON.exact,
      patterns: pageBundle?.patterns
        ? [...pageBundle.patterns, ...(EN_COMMON.patterns ?? [])]
        : EN_COMMON.patterns,
    };
    activeBundle = merged;
    loadedPathname = pathname;
    return merged;
  })();
  try {
    return await loadPromise;
  } finally {
    if (loadingPathname === pathname) {
      loadPromise = null;
      loadingPathname = null;
    }
  }
}

/** Register a custom bundle directly (used in unit tests). */
export function setActiveBundleForTest(bundle: TranslationBundle | null): void {
  activeBundle = bundle;
  loadedPathname =
    bundle === null ? null : typeof window !== 'undefined' ? window.location?.pathname ?? '/' : '/';
  loadingPathname = null;
  loadPromise = null;
  if (bundle === null) {
    originalDocTitle = null;
    translatedDocTitle = null;
  }
}

/** Apply `lang` to the document DOM, loading English bundles on demand. */
export async function applyDomLanguage(lang: AppLanguage): Promise<void> {
  if (typeof document === 'undefined') return;
  updateChromeLangAttributes(lang);
  updateLanguageSwitchers(lang);

  try {
    if (lang === 'en') {
      const bundle = await loadEnglishBundleForCurrentPage();
      // Re-check in case user switched back to 'nb' while bundle was loading.
      if (currentLanguage() !== 'en') return;
      if (document.body) translateSubtree(document.body, bundle);
      updateDocumentTitle('en', bundle);
      startObserver(bundle);
    } else {
      stopObserver();
      if (document.body) restoreSubtree(document.body);
      updateDocumentTitle('nb', null);
    }
  } catch (error: unknown) {
    // Offline, aborted navigation, or stale chunk hash after a deploy: keep
    // the page readable in Norwegian instead of raising an unhandled rejection.
    reportUnexpectedError(error);
  } finally {
    document.documentElement.dataset.i18nReady = 'true';
  }
}

export interface SetLanguageOptions {
  /** Persist choice to `localStorage` (default: true). */
  persist?: boolean;
  /** Sync choice to `/api/v1/account/preferences` when signed in (default: true). */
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
  await applyDomLanguage(lang);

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
 * Sync preferred language from `/auth/me` onto a fresh browser that has no local
 * override yet. Never overrides an explicit local toggle the visitor just made.
 */
export function syncLanguageFromSession(preferredLanguage: string | null | undefined): void {
  if (!preferredLanguage) return;
  const accountLang = normalizeLanguage(preferredLanguage);
  const localChoice = storedLanguage();
  if (localChoice === null && accountLang !== currentLanguage()) {
    void setLanguage(accountLang, { persist: false, syncAccount: false }).catch(
      (error: unknown) => reportUnexpectedError(error),
    );
  }
}

/**
 * Wire header toggle buttons and apply English immediately when active.
 * Called once on every page from `BaseLayout.astro`.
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
    if (boundLangToggleButtons.has(btn)) continue;
    boundLangToggleButtons.add(btn);
    btn.addEventListener('click', () => {
      const next: AppLanguage = currentLanguage() === 'en' ? 'nb' : 'en';
      void setLanguage(next).catch((error: unknown) => reportUnexpectedError(error));
    });
  }

  if (lang === 'en') {
    void applyDomLanguage('en').catch((error: unknown) => reportUnexpectedError(error));
  } else {
    document.documentElement.dataset.i18nReady = 'true';
  }
}
