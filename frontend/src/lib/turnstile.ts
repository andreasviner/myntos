/**
 * Optional Cloudflare Turnstile widget loader for public auth forms.
 *
 * When the backend does not return a `turnstile_site_key` from
 * `GET /api/v1/auth/providers`, this helper keeps the mount slot `hidden` and
 * loads zero third-party scripts so self-hosted installs, development builds,
 * and deployments without Turnstile stay completely network-quiet.
 */

const TURNSTILE_SCRIPT_URL =
  'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';

interface TurnstileApi {
  render(
    container: HTMLElement,
    options: {
      sitekey: string;
      theme?: 'light' | 'dark' | 'auto';
      language?: string;
      size?: 'normal' | 'compact' | 'flexible';
      callback?: (token: string) => void;
      'expired-callback'?: () => void;
      'error-callback'?: () => void;
    },
  ): string;
  reset(widgetId?: string): void;
  remove(widgetId?: string): void;
}

declare global {
  interface Window {
    turnstile?: TurnstileApi;
  }
}

export interface TurnstileController {
  /** Whether this deployment requires a Turnstile token before submitting. */
  readonly required: boolean;
  /** Current verified token, or null when required and not yet completed. */
  getToken(): string | null;
  /** Reset the widget after a rejected submission so the user can retry cleanly. */
  reset(): void;
  /** Tear down the mounted widget if present. */
  destroy(): void;
}

export interface MountTurnstileOptions {
  siteKey: string | null | undefined;
  language?: 'nb' | 'en';
  theme?: 'light' | 'dark' | 'auto';
}

let scriptLoadPromise: Promise<TurnstileApi | null> | null = null;

/** Reset cached script-loader promise (for unit tests). */
export function _resetTurnstileLoaderForTests(): void {
  scriptLoadPromise = null;
}

function loadTurnstileScript(): Promise<TurnstileApi | null> {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return Promise.resolve(null);
  }
  if (window.turnstile !== undefined) {
    return Promise.resolve(window.turnstile);
  }
  scriptLoadPromise ??= new Promise<TurnstileApi | null>((resolve) => {
    const existing = document.querySelector<HTMLScriptElement>(
      `script[src="${TURNSTILE_SCRIPT_URL}"]`,
    );
    if (existing !== null) {
      existing.addEventListener('load', () => resolve(window.turnstile ?? null), { once: true });
      existing.addEventListener(
        'error',
        () => {
          existing.remove();
          scriptLoadPromise = null;
          resolve(null);
        },
        { once: true },
      );
      return;
    }
    const script = document.createElement('script');
    script.src = TURNSTILE_SCRIPT_URL;
    script.async = true;
    script.defer = true;
    script.addEventListener('load', () => resolve(window.turnstile ?? null), { once: true });
    script.addEventListener(
      'error',
      () => {
        script.remove();
        scriptLoadPromise = null;
        resolve(null);
      },
      { once: true },
    );
    document.head.appendChild(script);
  });
  return scriptLoadPromise;
}

/**
 * Mount a Cloudflare Turnstile widget into `container` when `siteKey` is non-empty.
 *
 * Visibility is controlled strictly through the `hidden` attribute.
 */
export function mountTurnstile(
  container: HTMLElement | null,
  options: MountTurnstileOptions,
): TurnstileController {
  const siteKey = (options.siteKey ?? '').trim();
  if (container === null || siteKey === '') {
    if (container !== null) {
      container.hidden = true;
    }
    return {
      required: false,
      getToken: () => null,
      reset: () => {},
      destroy: () => {},
    };
  }

  let currentToken: string | null = null;
  let widgetId: string | null = null;
  let destroyed = false;

  container.hidden = false;

  void loadTurnstileScript().then((api) => {
    if (destroyed || api === null) return;
    try {
      widgetId = api.render(container, {
        sitekey: siteKey,
        theme: options.theme ?? 'auto',
        language: options.language ?? 'nb',
        size: 'flexible',
        callback: (token: string) => {
          currentToken = token.trim() || null;
        },
        'expired-callback': () => {
          currentToken = null;
        },
        'error-callback': () => {
          currentToken = null;
        },
      });
    } catch {
      widgetId = null;
      currentToken = null;
    }
  });

  return {
    required: true,
    getToken: () => currentToken,
    reset: () => {
      currentToken = null;
      if (widgetId !== null && window.turnstile !== undefined) {
        try {
          window.turnstile.reset(widgetId);
        } catch {
          // Blocked or detached widget must never crash error recovery or freeze submit buttons.
        }
      }
    },
    destroy: () => {
      destroyed = true;
      currentToken = null;
      if (widgetId !== null && window.turnstile !== undefined) {
        try {
          window.turnstile.remove(widgetId);
        } catch {
          // Ignore teardown errors if the widget or slot was already removed.
        }
        widgetId = null;
      }
      container.hidden = true;
    },
  };
}
