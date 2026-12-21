/**
 * Static navigation menus rendered by `BaseLayout.astro`.
 *
 * Extracted from the layout frontmatter so the layout template stays focused
 * on markup and shell orchestration. Labels stay in Norwegian Bokmål for
 * prerendered HTML and are translated at runtime by `src/lib/i18n/en/common.ts`.
 */

export interface HeaderFeatureLink {
  href: string;
  title: string;
  blurb: string;
  icon: string;
}

export interface CompanyAccountLink {
  href: string;
  label: string;
  icon: string;
  kiOnly?: boolean;
  booksOnly?: boolean;
}

/** Eight balanced choices with short blurbs and icons so the "Funksjoner" menu breathes. */
export const NAV_FEATURES: HeaderFeatureLink[] = [
  {
    href: '/funksjoner/#kontantstrom',
    title: 'Kontantstrøm og bilag',
    blurb: 'Kvitteringer og bokføring',
    icon: 'M5 4h14v16l-3-2-4 2-4-2-3 2V4Zm3 5h8M8 13h5',
  },
  {
    href: '/funksjoner/#faktura',
    title: 'Faktura og EHF',
    blurb: '§ 5-1, KID og e-faktura',
    icon: 'M6 3h9l4 4v14H6V3Zm8 1v4h4M9 12h6M9 16h4',
  },
  {
    href: '/funksjoner/#lonn',
    title: 'Lønn, timer og HR',
    blurb: 'Skattekort, a-melding og ferie',
    icon: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2m12-12a4 4 0 1 1-8 0 4 4 0 0 1 8 0Zm6 12v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75',
  },
  {
    href: '/funksjoner/#skattemelding',
    title: 'Mva, skatt og årsoppgjør',
    blurb: 'Mva, AS/ENK, RF-1086 og RR-0002',
    icon: 'M4 20h16M6 20V10m4 10V10m4 10V10m4 10V10M3 10l9-6 9 6',
  },
  {
    href: '/funksjoner/#bank',
    title: 'Bank og SAF-T',
    blurb: 'PSD2, avstemming og eksport',
    icon: 'M3 7h18v11H3V7Zm0 4h18M7 15h3',
  },
  {
    href: '/funksjoner/#analyse',
    title: 'Analyse og KI-revisor',
    blurb: 'Tall over tid og kontroll',
    icon: 'M4 19h16M7 16V9m5 7V5m5 11v-5',
  },
  {
    href: '/ki/about/',
    title: 'KI i Myntos',
    blurb: 'Personvern i EØS og fire nivåer',
    icon: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Z',
  },
  {
    href: '/api/',
    title: 'API og kildekode',
    blurb: 'OpenAPI 3.1 og KI-agenter',
    icon: 'M8 9l-3 3 3 3m8-6 3 3-3 3m-5 2 2-10',
  },
];

/**
 * Top two entry points inside the public "Kom i gang" dropdown, paired with
 * short moving-guide links below from `data/flytting.ts` without long prose.
 */
export const GETTING_STARTED_FEATURED: HeaderFeatureLink[] = [
  {
    href: '/kom-i-gang/',
    title: 'Flytt regnskapet hit',
    blurb: 'Sjekkliste for byttet',
    icon: 'M5 12h14m-5-5 5 5-5 5',
  },
  {
    href: '/kontohjelp/',
    title: 'Kontohjelp og ordbok',
    blurb: 'NS 4102 og mva-regler',
    icon: 'M5 4h11a3 3 0 0 1 3 3v13H7a2 2 0 0 0-2 2V4Zm0 16a2 2 0 0 1 2-2h12',
  },
];

/**
 * Top-right company/account menu: only company switching, company setup, and
 * the user's own account. Other accounting modules stay grouped and searchable
 * under "Mer" in the header so neither the company menu nor the top bar fills
 * up with text.
 */
export const COMPANY_ACCOUNT_LINKS: CompanyAccountLink[] = [
  {
    href: '/organisasjon/#selskap',
    label: 'Innstillinger for selskapet',
    icon: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm7.4-2a7.5 7.5 0 0 0 .1-1 7.5 7.5 0 0 0-.1-1l2-1.5-2-3.4-2.3.9a7.3 7.3 0 0 0-1.7-1l-.4-2.4H9.1l-.4 2.4a7.3 7.3 0 0 0-1.7 1l-2.3-.9-2 3.4 2 1.5a7.5 7.5 0 0 0-.1 1c0 .3 0 .7.1 1l-2 1.5 2 3.4 2.3-.9a7.3 7.3 0 0 0 1.7 1l.4 2.4h5.8l.4-2.4a7.3 7.3 0 0 0 1.7-1l2.3.9 2-3.4-2-1.5Z',
    booksOnly: true,
  },
  {
    href: '/utvikler/',
    label: 'Utviklerinnstillinger',
    icon: 'M8 9l-3 3 3 3m8-6 3 3-3 3m-5 2 2-10',
    booksOnly: true,
  },
  {
    href: '/webhooks/',
    label: 'Utgående webhooks',
    icon: 'M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71',
    booksOnly: true,
  },
  {
    href: '/planer/',
    label: 'KI-planer',
    icon: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Z',
    kiOnly: true,
    booksOnly: true,
  },
  {
    href: '/ki/about/',
    label: 'Om KI i Myntos',
    icon: 'M12 3 5 6v6c0 4.6 3 8.2 7 9.5 4-1.3 7-4.9 7-9.5V6l-7-3Z',
    kiOnly: true,
    booksOnly: true,
  },
  {
    href: '/kontohjelp/',
    label: 'Kontohjelp og ordbok',
    icon: 'M5 4h11a3 3 0 0 1 3 3v13H7a2 2 0 0 0-2 2V4Zm0 16a2 2 0 0 1 2-2h12',
  },
  {
    href: '/?forside=1',
    label: 'Offentlig forside',
    icon: 'M3 10.5 12 3l9 7.5M5 9.5V20h14V9.5',
  },
  {
    href: '/konto/',
    label: 'Din konto',
    icon: 'M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2m12-12a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z',
  },
];
