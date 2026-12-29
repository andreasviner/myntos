/**
 * Shared client-side language state, account sync, and lossless DOM translation
 * runtime for Myntos standalone portals (`ansatt.myntos.no`, `timelister.myntos.no`).
 *
 * Norwegian Bokmål (`nb`) is the default: when active, no DOM walk or
 * MutationObserver runs. Switching to English (`en`) translates static markup,
 * attributes (`placeholder`, `aria-label`, `title`, `alt`), `<title>`, and live
 * DOM mutations synchronously, and restores every original Norwegian node
 * losslessly on switch-back.
 */

export type AppLanguage = 'nb' | 'en';

export interface PatternRule {
  pattern: RegExp;
  replace: string | ((substring: string, ...args: string[]) => string);
}

export interface TranslationBundle {
  exact: Readonly<Record<string, string>>;
  patterns?: readonly PatternRule[];
}

export interface SetLanguageOptions {
  /** Persist choice to `localStorage` (default: true). */
  persist?: boolean;
  /** Sync choice to `PATCH /api/v1/account/preferences` when signed in (default: true). */
  syncAccount?: boolean;
}

export interface PortalI18nConfig {
  bundle: TranslationBundle;
  protectedTextIds: ReadonlySet<string>;
  portalHosts: ReadonlySet<string>;
  explicitLinkIds?: ReadonlySet<string>;
  explicitLinkClasses?: readonly string[];
  reportUnexpectedError: (error: unknown) => void;
}

export const LANG_STORAGE_KEY = 'myntos.lang';
export const LANG_EVENT = 'myntos:language';

const TRANSLATABLE_ATTRS = ['placeholder', 'aria-label', 'title', 'alt', 'data-label'] as const;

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

function safeStorage(): Storage | null {
  try {
    return typeof window !== 'undefined' && window.localStorage ? window.localStorage : null;
  } catch {
    return null;
  }
}

function readStoredLanguage(): AppLanguage | null {
  try {
    const stored = safeStorage()?.getItem(LANG_STORAGE_KEY);
    return stored === 'en' || stored === 'nb' ? stored : null;
  } catch {
    return null;
  }
}

export function lookupExact(
  exact: Readonly<Record<string, string>>,
  key: string,
): string | undefined {
  return Object.hasOwn(exact, key) ? exact[key] : undefined;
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

/** Add or strip `?lang=en` on a cross-portal URL based on the active language. */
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

export function createPortalI18n(config: PortalI18nConfig) {
  const {
    bundle: defaultBundle,
    protectedTextIds,
    portalHosts,
    explicitLinkIds = new Set<string>(),
    explicitLinkClasses = [],
    reportUnexpectedError,
  } = config;

  let observer: MutationObserver | null = null;
  let applying = false;
  let originalDocTitle: string | null = null;
  let translatedDocTitle: string | null = null;
  let accountLanguageSyncHandler: ((lang: AppLanguage) => Promise<unknown>) | null = null;

  const originalTextNodes = new WeakMap<Text, string>();
  const translatedTextNodes = new WeakMap<Text, string>();
  const originalAttrs = new WeakMap<Element, Map<string, string>>();
  const translatedAttrs = new WeakMap<Element, Map<string, string>>();
  const boundLangToggleButtons = new WeakSet<HTMLButtonElement>();

  /**
   * Translate a single Norwegian string using the English bundle (or a custom bundle).
   * Preserves leading and trailing whitespace so inline links and `<strong>` spacing stay exact.
   */
  function translateText(raw: string, bundle: TranslationBundle | null = defaultBundle): string {
    if (!bundle || raw === '') return raw;
    const trimmedStart = raw.trimStart();
    if (trimmedStart === '') return raw;
    const body = trimmedStart.trimEnd();
    const lead = raw.slice(0, raw.length - trimmedStart.length);
    const trail = raw.slice(lead.length + body.length);

    const key = normalizeTextKey(body);
    const direct = lookupExact(bundle.exact, key);
    if (direct !== undefined) return `${lead}${direct}${trail}`;

    // Trailing punctuation / arrow fallback (e.g. "Kontonummer:" or "Laster …" or "Timelister ↗")
    // in O(n) without regex backtracking on long whitespace runs.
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
        if (rule.pattern.global || rule.pattern.sticky) {
          rule.pattern.lastIndex = 0;
        }
        if (rule.pattern.test(key)) {
          if (rule.pattern.global || rule.pattern.sticky) {
            rule.pattern.lastIndex = 0;
          }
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

  function hasSkipDataAttr(el: Element): boolean {
    return (
      el.hasAttribute('data-no-translate') ||
      el.hasAttribute('data-session-company') ||
      el.hasAttribute('data-session-name')
    );
  }

  function isSkippedForText(el: Element | null): boolean {
    let cur: Element | null = el;
    while (cur !== null) {
      if (SKIP_TEXT_TAGS.has(cur.tagName)) return true;
      if (cur.id && protectedTextIds.has(cur.id)) return true;
      if (hasSkipDataAttr(cur)) return true;
      cur = cur.parentElement;
    }
    return false;
  }

  function isSkippedForAttrs(el: Element | null): boolean {
    let cur: Element | null = el;
    while (cur !== null) {
      if (SKIP_ATTR_TAGS.has(cur.tagName)) return true;
      if (hasSkipDataAttr(cur)) return true;
      if (cur !== el && cur.id && protectedTextIds.has(cur.id)) return true;
      cur = cur.parentElement;
    }
    return false;
  }

  function translateTextNode(node: Text, bundle: TranslationBundle): void {
    if (isSkippedForText(node.parentElement)) return;
    const current = node.nodeValue ?? '';
    if (current.trim() === '') return;

    if (translatedTextNodes.get(node) === current) return;

    originalTextNodes.set(node, current);
    const next = translateText(current, bundle);
    if (next !== current) {
      translatedTextNodes.set(node, next);
      node.nodeValue = next;
    } else {
      translatedTextNodes.delete(node);
    }
  }

  function restoreTextNode(node: Text): void {
    const original = originalTextNodes.get(node);
    if (original !== undefined && node.nodeValue !== original) {
      node.nodeValue = original;
    }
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

    let oMap = originalAttrs.get(el);
    if (!oMap) {
      oMap = new Map();
      originalAttrs.set(el, oMap);
    }
    oMap.set(attr, value);
    const next = translateText(value, bundle);
    if (next !== value) {
      if (!tMap) {
        tMap = new Map();
        translatedAttrs.set(el, tMap);
      }
      tMap.set(attr, next);
      apply(next);
    } else {
      tMap?.delete(attr);
    }
  }

  function translateElementAttrs(el: Element, bundle: TranslationBundle): void {
    if (isSkippedForAttrs(el)) return;
    for (const attr of TRANSLATABLE_ATTRS) {
      const value = el.getAttribute(attr);
      if (value !== null) {
        translateSingleAttr(el, attr, value, bundle, (next) => el.setAttribute(attr, next));
      }
    }
    if (el.tagName === 'OPTGROUP') {
      const labelValue = el.getAttribute('label');
      if (labelValue !== null) {
        translateSingleAttr(el, 'label', labelValue, bundle, (next) =>
          el.setAttribute('label', next),
        );
      }
    }
    if (
      typeof HTMLInputElement !== 'undefined' &&
      el instanceof HTMLInputElement &&
      (el.type === 'submit' || el.type === 'button')
    ) {
      translateSingleAttr(el, 'value', el.value, bundle, (next) => {
        el.value = next;
      });
    }
  }

  function restoreElementAttrs(el: Element): void {
    const oMap = originalAttrs.get(el);
    if (!oMap) return;
    for (const [attr, value] of oMap.entries()) {
      if (
        attr === 'value' &&
        typeof HTMLInputElement !== 'undefined' &&
        el instanceof HTMLInputElement
      ) {
        el.value = value;
      } else if (el.getAttribute(attr) !== value) {
        el.setAttribute(attr, value);
      }
    }
    translatedAttrs.delete(el);
  }

  function translateSubtree(root: Node, bundle: TranslationBundle | null = defaultBundle): void {
    if (!bundle || typeof document === 'undefined' || typeof Node === 'undefined') return;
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
          // Keep `<template>.content` pristine in Norwegian: `WeakMap` originals
          // are keyed by node identity and do not transfer across `cloneNode(true)`.
          // Cloned fragments are translated when mounted via the MutationObserver.
          translateElementAttrs(current as Element, bundle);
        }
        current = walker.nextNode();
      }
    } finally {
      applying = prev;
    }
  }

  function restoreSubtree(root: Node): void {
    if (typeof document === 'undefined' || typeof Node === 'undefined') return;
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
    if (
      typeof MutationObserver === 'undefined' ||
      typeof document === 'undefined' ||
      !document.body
    ) {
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
      attributeFilter: [...TRANSLATABLE_ATTRS, 'label'],
    });
  }

  function updateDocumentTitle(lang: AppLanguage): void {
    if (typeof document === 'undefined') return;
    if (lang === 'en') {
      if (
        originalDocTitle === null ||
        (translatedDocTitle !== null && document.title !== translatedDocTitle)
      ) {
        originalDocTitle = document.title;
      }
      const next = translateText(originalDocTitle, defaultBundle);
      translatedDocTitle = next;
      document.title = next;
    } else {
      if (
        originalDocTitle !== null &&
        (translatedDocTitle === null || document.title === translatedDocTitle)
      ) {
        document.title = originalDocTitle;
      }
      translatedDocTitle = null;
    }
  }

  /** Sync cross-portal links (`?lang=en` in English) and OIDC provider start links (`?lang=nb|en`). */
  function syncCrossPortalLinks(lang: AppLanguage = currentLanguage()): void {
    if (typeof document === 'undefined') return;
    const currentOrigin = typeof window !== 'undefined' ? window.location?.origin ?? '' : '';
    const candidates = document.querySelectorAll<HTMLAnchorElement>('a[href]');
    for (const link of candidates) {
      if (!link.href || link.hasAttribute('data-fb-link')) continue;
      try {
        const url = new URL(link.href);
        if (url.protocol !== 'https:' && url.protocol !== 'http:') continue;
        const isOAuthStart = /\/api\/v1\/auth\/[^/]+\/start$/.test(url.pathname);
        const isPortalHost = portalHosts.has(url.hostname);
        const isExplicitId = Boolean(link.id && explicitLinkIds.has(link.id));
        const isExplicitClass =
          explicitLinkClasses.length > 0 &&
          explicitLinkClasses.some((cls) => link.classList?.contains(cls));
        if (!isOAuthStart && !isPortalHost && !isExplicitId && !isExplicitClass) continue;
        if (!isOAuthStart && currentOrigin && url.origin === currentOrigin) continue;
        if (isOAuthStart) {
          url.searchParams.set('lang', lang);
        } else if (lang === 'en') {
          url.searchParams.set('lang', 'en');
        } else {
          url.searchParams.delete('lang');
        }
        const nextHref = url.toString();
        if (link.href !== nextHref) link.href = nextHref;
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

  function applyDomLanguage(lang: AppLanguage): void {
    if (typeof document === 'undefined') return;
    updateChromeLangAttributes(lang);
    updateLanguageSwitchers(lang);

    if (lang === 'en') {
      if (document.body) translateSubtree(document.body, defaultBundle);
      updateDocumentTitle('en');
      startObserver(defaultBundle);
    } else {
      stopObserver();
      if (document.body) restoreSubtree(document.body);
      updateDocumentTitle('nb');
    }

    document.documentElement.dataset.i18nReady = 'true';
  }

  /**
   * Register the authenticated API callback used by `setLanguage` to persist the
   * user's preferred language on the account. Registered by `api.ts` at module
   * load so `i18n.ts` does not hold a circular dynamic import back to `api.ts`.
   */
  function registerAccountLanguageSync(
    handler: ((lang: AppLanguage) => Promise<unknown>) | null,
  ): void {
    accountLanguageSyncHandler = handler;
  }

  /** Switch the UI language immediately, optionally persisting to localStorage and the account. */
  async function setLanguage(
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

    if (typeof document !== 'undefined' && typeof CustomEvent !== 'undefined') {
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
  function syncLanguageFromSession(preferredLanguage: string | null | undefined): void {
    if (!preferredLanguage) return;
    const accountLang = normalizeLanguage(preferredLanguage);
    const localChoice = storedLanguage();
    if (localChoice === null && accountLang !== currentLanguage()) {
      void setLanguage(accountLang, { persist: false, syncAccount: false });
    }
  }

  /** Wire header toggle buttons and apply English immediately when active. */
  function initI18n(): void {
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
        void setLanguage(next);
      });
    }

    if (lang === 'en') {
      applyDomLanguage('en');
    } else {
      document.documentElement.dataset.i18nReady = 'true';
    }
  }

  return {
    translateText,
    syncCrossPortalLinks,
    registerAccountLanguageSync,
    setLanguage,
    syncLanguageFromSession,
    initI18n,
  };
}
