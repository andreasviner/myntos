# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- **Primary (Accounting workspace & public site, `myntos.no`):** Founders and owners of Norwegian aksjeselskaper (AS), enkeltpersonforetak (ENK), holding companies, farms (*landbruk*), and associations (*foreninger*) doing their own bookkeeping, invoicing, payroll, VAT, and annual statutory filings.
- **Accountants & bureaus (`myntos.no`):** Norwegian *regnskapsførere* managing multiple isolated client companies from one account, switching companies across pages with role-based per-company permissions.
- **Employees (`ansatt.myntos.no` & `timelister.myntos.no`):** Staff logging hours and live clock-ins, viewing payslips, shifts, vacation balances, and submitting expenses or leave requests strictly isolated from company accounting data.

## Product Purpose

Myntos is a permanent free Norwegian accounting program (`0 kr` forever) with public source code, built for full compliance with Norwegian *bokføringsloven* and direct statutory filing to Skatteetaten and Regnskapsregisteret through Altinn. Success means small businesses and accountants complete bookkeeping, invoicing, payroll, VAT, and year-end reporting with calm confidence, zero surprise paywalls, and full legal traceability, while employees manage time, shifts, leave, and payslips effortlessly in dedicated zero-accounting portals.

## Positioning

- **Permanent `0 kr` core accounting:** Unlimited vouchers, users, and companies, 100% free Peppol EHF e-invoicing (sending and receiving, with no EHF limit; only a default anti-abuse safeguard lifted free of charge on email to `kontakt@myntos.no`), built-in EEA AI («Lite»), file-based bank reconciliation (`camt.053`, Nets OCR / `camt.054`, `pain.001`/`pain.002`), and `0 kr` statutory filings (MVA, A-melding, Skattemelding AS/ENK, RF-1086, RR-0002). Paid tiers exist strictly as optional larger AI models and live Open Banking / PSD2 bank integration (which carries a recurring per-company aggregator fee).
- **Public source code (Elastic License 2.0):** Verifiable and self-hostable (referred to as *offentlig kildekode* / *public source code*, never *åpen kildekode* / *open source*).
- **Strict EEA privacy and zero-retention AI:** Accounting databases and receipts stay inside the EEA; built-in AI runs in Norway/EU-EEA with zero model training, zero provider retention, and a per-company off switch.
- **API-first and agent-ready:** Every page uses documented `/api/v1` endpoints, accompanied by agent skills and help articles in `docs/agents/`.

## Operating Context

- **Three Astro 7 prerendered frontends** deployed to Cloudflare Workers/Pages talking to FastAPI (`api.myntos.no`):
  - `frontend/` (`myntos.no`): ~120 pages covering public marketing/SEO/docs (Persuade & Read) and the signed-in accounting application (Operate).
  - `ansatt/` (`ansatt.myntos.no`): Employee self-service portal (payslips, shifts, vacation/leave, expenses/travel, private employee AI).
  - `timelister/` (`timelister.myntos.no`): Employee timesheet and live clock-in portal plus manager approval queue.
- **Bilingual delivery:** Prerendered HTML is Norwegian Bokmål (`nb`) by default (except `/about/`), with runtime English (`en`) opt-in via code-split bundles (`lib/i18n.ts`) and zero FOUC.
- **Strict tenancy isolation:** One active company at a time (`myntos.company`). Every working page names its active company in its own heading; the underlying account (*organisasjon*) is never printed on screen.

## Capabilities and Constraints

- **Legal & accounting invariants:** Posted vouchers are immutable (corrected only via linked reversal); receipt archive is append-only; monetary values use `Decimal` end-to-end; irreversible actions (issuing invoices, closing years, statutory filings) use explicit review cards showing backend compliance checks rather than `window.confirm()`.
- **Frontend architectural invariants (`docs/frontend-conventions.md`):**
  - Visibility is controlled exclusively via the `hidden` attribute (`[hidden] { display: none !important; }`).
  - Astro scoped `<style>` does not match script-created DOM nodes; shared or dynamically generated UI rules belong in global layout CSS or `:global()`.
  - `compressHTML: true` preserves word spaces across markup line breaks.
  - Renaming visible UI labels or steps requires updating matching help articles in `docs/agents/help/`.
  - Signed-in dashboard markup on `/` lives inside `<template id="dashboard-view">` so crawlers index only the public landing page.
- **Privacy & security:** Zero external third-party font CDNs, analytics, or advertising trackers anywhere on the site (public or signed-in); strict CSP (`_headers`); only the strictly necessary `myntos_session` cookie (no cookie consent banner).
- **Copy rules:** Norwegian Bokmål default; never use em dashes (U+2014) anywhere in user-facing copy (use commas, colons, periods, parentheses, middle dots `·`, or en dashes `–` for ranges/empty cells); never use stress accents (`én`/`étt`); never use «åpen kildekode» / «open source»; only reference `kontakt@myntos.no` (or `conduct@myntos.no` for Code of Conduct).
- **Bank integration (live PSD2 + permanent `0 kr` file flows):** Live Open Banking / PSD2 bank integration via ZTL Payment V2 (90 Norwegian banks, live booked/available balances, scheduled AIS sync up to 4×/day per PSD2 RTS, direct BankID domestic/FX/payroll/supplier/MVA/tax payments, and 1-click booking) is built and available on paid plans in production (and open in sandbox / self-hosted setups with own credentials), while manual `camt.053`, Nets OCR / `camt.054`, and `pain.001`/`pain.002` remain `0 kr` forever. Remaining unbuilt channels (e.g. B2C eFaktura 2.0, AvtaleGiro, and postal letter dispatch) are disclosed openly.
- **Public repo boundary:** Zero references to private sibling products in `myntos/`.

## Brand Commitments

- **Product name:** Always `Myntos` (byte-identical on homepage heading, schema.org `name`, and Google OAuth brand review).
- **Visual identity:** Charcoal ink and calm Norwegian ledger green (`#0b7a61` light / `#38b791` dark), paired with the parametric SVG green-coin mascot **«Mynt»** and orbiting loader **«Kjerne»** (`frontend/src/lib/mascot.ts`), reading CSS custom properties (`--mascot-*`, `--logo-*`) so light and dark themes switch without JS.
- **Reserved color meanings:** Red (`--danger`) is reserved exclusively for errors and destructive deletion (never expenses or routine costs); Royal Blue (`--ultra`) marks Ultra AI tier features; Nordic Indigo (`--kronel-indigo`) marks sister product Kronel banners/cards only.
- **Voice:** Clear, direct, factual Norwegian Bokmål (and plain English), explaining Norwegian accounting concepts without hype or corporate jargon.

## Evidence on Hand

- Live production feature pages and structured comparison/migration datasets (`frontend/src/data/`).
- Public source repository (`https://github.com/andreasviner/myntos`), OpenAPI 3.1 docs (`/api/`), and `llms.txt`.
- Parametric brand assets: `Logo.astro`, `Mascot.astro`, `Loader.astro`, `KronelLogo.astro`, and colorblind-safe SVG charts (`lib/charts.ts`).
- **Absences not to fabricate:** No customer testimonials, user count badges, press logos, third-party review ratings, or unbuilt integrations.

## Product Principles

1. **Calm authority over visual noise:** Accounting is high-stakes legal work; surfaces prioritize legibility, tabular numbers, clear state, and quiet confidence.
2. **Honesty before persuasion:** State `0 kr` clearly, disclose what is not built yet, and let backend validation speak directly instead of hiding friction behind marketing claims.
3. **One coherent family across all three portals:** A user moving between `myntos.no`, `ansatt.myntos.no`, and `timelister.myntos.no` should feel immediate familiarity in controls, status semantics, and dark/light parity while knowing clearly which boundary they are in.
4. **Decide where possible, warn only when needed:** Pre-fill known company/registry facts, fold long detail lists, reserve red for irreversible danger, and keep every working page anchored to the active company.
5. **Simple surface, strict ledger underneath:** Most users are business owners, not accountants. Lead every screen with the everyday action in plain language and handle the compliant Norwegian bookkeeping automatically behind the scenes. Keep statutory paragraph citations (`§`), NS 4102 account numbers, background voucher breakdowns, and optional edge-case overrides inside collapsed `<details>` («Avansert» / «Regnskapsdetaljer») or dedicated ledger views (`/bilag/`, `/regnskap/`), while keeping real consequences and warnings directly visible.

## Accessibility & Inclusion

- Maintain WCAG AA contrast (≥ 4.5:1 body text, ≥ 3:1 UI controls and large headings) in both light and dark themes.
- Full keyboard operability: skip links (`#innhold`), visible `:focus-visible` indicators on every interactive element, native `<dialog>` modal focus trapping, and logical tab order.
- Honor `prefers-reduced-motion: reduce` across every layout and component, including skeletons and loaders.
- Maintain ≥ 44px effective touch targets on mobile navigation and primary controls across all three frontends.
- Preserve colorblind-safe data visualization tokens (`--chart-1` through `--chart-6`).
