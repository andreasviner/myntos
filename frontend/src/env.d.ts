/// <reference types="astro/client" />

interface ImportMetaEnv {
  /**
   * Absolute base URL of the Myntos API, e.g. `https://api.myntos.no`.
   * Set to `""` (empty string) for same-origin reverse-proxy deployments (Docker).
   */
  readonly PUBLIC_API_BASE_URL?: string;
  /** Canonical public site URL (used for sitemap, canonical tags, and `/llms.txt`). */
  readonly PUBLIC_SITE_URL?: string;
  /** Optional separated employee timesheet portal URL (set `""` when not deployed). */
  readonly PUBLIC_TIMELISTER_BASE_URL?: string;
  /** Optional separated employee self-service portal URL (set `""` when not deployed). */
  readonly PUBLIC_ANSATT_BASE_URL?: string;
  /** Optional independent edge status monitor URL serving `/status.json`. */
  readonly PUBLIC_STATUS_EDGE_URL?: string;
  /** Optional ChatGPT App Directory listing URL shown on the MCP integration card. */
  readonly PUBLIC_CHATGPT_APP_URL?: string;
  /**
   * Optional Trustpilot review URL (e.g. `https://no.trustpilot.com/review/myntos.no`).
   * Left unset by default so self-hosted builds never point at Myntos's own review page.
   */
  readonly PUBLIC_TRUSTPILOT_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
