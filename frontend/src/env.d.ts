/// <reference types="astro/client" />

interface ImportMetaEnv {
  /**
   * Absolute base URL of the Myntos API, e.g. `https://api.myntos.no`.
   *
   * Inlined at build time, so a deployment that points at the wrong backend
   * has to be rebuilt, not reconfigured. Defaults to `http://localhost:8000`
   * when unset. See `frontend/.env.example`.
   */
  readonly PUBLIC_API_BASE_URL?: string;
  /**
   * Optional Google tag / Google Ads container ID (e.g. `AW-847451431`).
   *
   * Unset by default so local development and self-hosted installations never
   * load Google scripts or render a cookie consent banner. Only loaded on
   * public marketing and onboarding pages in Advanced Consent Mode v2
   * (cookieless `denied` with `ads_data_redaction: true` until the visitor
   * clicks «Godta»); never loaded on signed-in accounting pages.
   */
  readonly PUBLIC_GOOGLE_ADS_ID?: string;
  /**
   * Optional Google Ads conversion label for account sign-ups (the part after
   * `AW-XXXXXXXXX/`). When set, `trackSignUp` fires a `conversion` event to
   * `${PUBLIC_GOOGLE_ADS_ID}/${PUBLIC_GOOGLE_ADS_SIGNUP_LABEL}` in addition to
   * the `sign_up` event.
   */
  readonly PUBLIC_GOOGLE_ADS_SIGNUP_LABEL?: string;
  /**
   * Optional Google Ads conversion label for first company setup on
   * `/nytt-selskap/`. When set, `trackFirstCompanyCreated` fires a `conversion`
   * event to `${PUBLIC_GOOGLE_ADS_ID}/${PUBLIC_GOOGLE_ADS_COMPANY_LABEL}` in
   * addition to the `company_created` event.
   */
  readonly PUBLIC_GOOGLE_ADS_COMPANY_LABEL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
