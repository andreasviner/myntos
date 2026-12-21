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
   * Optional Trustpilot review URL (e.g. `https://no.trustpilot.com/review/myntos.no`).
   *
   * Rendered strictly as a plain external link (zero third-party scripts or
   * cookies) in the signed-in slim footer on working pages, and included in
   * `Organization.sameAs` and `SoftwareApplication.sameAs` JSON-LD for search
   * engines. Left unset by default so self-hosted builds never point at
   * Myntos's own review page.
   */
  readonly PUBLIC_TRUSTPILOT_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
