/**
 * Client-side language state, account sync, and lossless DOM translation runtime
 * for the Myntos Employee Portal (`ansatt.myntos.no`).
 *
 * Delegates to `portal-shared/i18n.ts` with Ansattportal's protected IDs,
 * cross-portal hosts, and `EN_BUNDLE` dictionary.
 */

import {
  LANG_EVENT,
  LANG_STORAGE_KEY,
  applyLanguageHeader,
  createPortalI18n,
  currentLanguage,
  isEnglish,
  normalizeLanguage,
  normalizeTextKey,
  storedLanguage,
  t,
  withLangParam,
  type AppLanguage,
  type SetLanguageOptions,
} from '../../../portal-shared/i18n';
import { reportUnexpectedError } from './clienterrors';
import { EN_BUNDLE, EN_EXACT, EN_PATTERNS } from './i18n_en';

export {
  EN_EXACT,
  EN_PATTERNS,
  LANG_EVENT,
  LANG_STORAGE_KEY,
  applyLanguageHeader,
  currentLanguage,
  isEnglish,
  normalizeLanguage,
  normalizeTextKey,
  storedLanguage,
  t,
  withLangParam,
  type AppLanguage,
  type SetLanguageOptions,
};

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

const portalHosts = new Set(['myntos.no', 'timelister.myntos.no']);
const env = (import.meta as { env?: Record<string, string | undefined> }).env;
for (const raw of [env?.PUBLIC_MYNTOS_BASE_URL, env?.PUBLIC_TIMELISTER_BASE_URL]) {
  if (!raw) continue;
  try {
    portalHosts.add(new URL(raw).hostname);
  } catch {
    // Ignore malformed build-time URL
  }
}

const runtime = createPortalI18n({
  bundle: EN_BUNDLE,
  protectedTextIds: SKIP_TEXT_IDS,
  portalHosts,
  explicitLinkIds: new Set([
    'link-timelister',
    'link-regnskap',
    'link-full-account',
    'dash-tl-btn',
    'portal-footer-home',
    'portal-footer-privacy',
  ]),
  explicitLinkClasses: ['feedback-dialog-more'],
  reportUnexpectedError,
});

export const {
  translateText,
  syncCrossPortalLinks,
  registerAccountLanguageSync,
  setLanguage,
  syncLanguageFromSession,
  initI18n,
} = runtime;
