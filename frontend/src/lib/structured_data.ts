/**
 * Machine-readable identity and base schema.org `@graph` emitted by
 * `BaseLayout.astro`.
 *
 * Google's OAuth brand review previously rejected the home page because the
 * consent-screen app name ("Myntos") did not match every `name` in the page's
 * structured data, and because the page shipped no Open Graph or JSON-LD tags.
 * `APP_NAME` is therefore the single place the product name is asserted to
 * machines, and every `name` in the base graph must stay byte-identical to it
 * (enforced by `scripts/check-seo.mjs` on `/`).
 *
 * Entity boundaries in `sameAs` are kept strict: `sameAs` asserts identity
 * (`A === B`), so sister products and separate websites do not belong in it.
 * The `#software` and `#source` nodes anchor Myntos directly to its public
 * GitHub repository and review/directory profiles as an independent product.
 */

import { safeExternalHttpsUrl, safeJsonForScript } from './links';

export const APP_NAME = 'Myntos';

/**
 * The link-preview picture, 1200x630, drawn by `pnpm og-image`. It was the
 * 192px favicon until 2026-10-16, which every chat client rendered as a small
 * coin with no words.
 */
export const OG_IMAGE = {
  url: 'https://myntos.no/og-image.png',
  width: 1200,
  height: 630,
} as const;

export const GITHUB_REPO_URL = 'https://github.com/andreasviner/myntos';
export const BRREG_ENTITY_URL = 'https://virksomhet.brreg.no/nb/oppslag/enheter/938193045';
export const LINKEDIN_URL = 'https://www.linkedin.com/company/myntos';
export const SAASHUB_URL = 'https://www.saashub.com/myntos';
export const LICENSE_URL = 'https://www.elastic.co/licensing/elastic-license';

export interface BaseStructuredDataOptions {
  canonical: string;
  description: string;
  lang: 'nb' | 'en';
  kiFromPrice: string;
  trustpilotUrl: string | null;
  schema?: Record<string, unknown>[];
  dateModified?: string;
  /**
   * When false, secondary pages (glossary, calculators, legal pages) reference
   * `#software` by `@id` instead of repeating the full ~5.5 KB
   * `SoftwareApplication` + `SoftwareSourceCode` definitions on every URL.
   */
  includeFullSoftware?: boolean;
}

const CORE_SOFTWARE_EXACT_PATHS: ReadonlySet<string> = new Set([
  '/',
  '/about/',
  '/api/',
  '/betalte-tillegg/',
  '/funksjoner/',
  '/gratis-regnskapsprogram/',
  '/ki/about/',
  '/ki/selvhosting/',
  '/llms/',
  '/planer/',
  '/priser/',
  '/selvhosting/',
  '/sikkerhet/',
  '/kvantesikkerhet/',
]);

const CORE_SOFTWARE_PREFIXES: readonly string[] = [
  '/kom-i-gang/',
  '/regnskapsprogram/',
  '/sammenlign/',
];

/** True when a route should emit the full `SoftwareApplication` + `SoftwareSourceCode` graph nodes. */
export function isCoreSoftwareSchemaPath(pathname: string): boolean {
  const normalized = pathname.endsWith('/') ? pathname : `${pathname}/`;
  return (
    CORE_SOFTWARE_EXACT_PATHS.has(normalized) ||
    CORE_SOFTWARE_PREFIXES.some((prefix) => normalized.startsWith(prefix))
  );
}

function buildSoftwareDescription(lang: 'nb' | 'en', kiFromPrice: string): string {
  if (lang === 'en') {
    return `Myntos is permanent free bookkeeping and accounting software (0 NOK/month forever, no trial period, unlimited vouchers and users) for Norwegian companies (AS, ENK, holding companies, associations, and accountants), with public source code. Its built-in AI runs inside Norway and the EU/EEA with zero model training and no retention, reading receipts and drafting invoices for every company at 0 NOK; optional monthly plans from ${kiFromPrice} NOK excluding VAT add larger models in the EU (including closed-weights «Ultra» on KI Pro and KI Ekspert) and live Open Banking / PSD2 bank integration via ZTL Payment (90 Norwegian banks, live balances, scheduled sync, and BankID payments). It records payments with receipts, issues § 5-1 invoices with KID, sends and receives Peppol EHF e-invoices 100% free with no EHF limit, connects webshops, payment gateways, and POS systems at 0 NOK (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, and signed webhooks), manages supplier invoices (leverandørreskontro) and approvals, runs payroll with electronic skattekort, timesheets, travel claims, payslips and A-melding (A02/A03/A07), files VAT returns (MVA-melding), AS and ENK tax returns (skattemelding with næringsspesifikasjon), shareholder register returns (RF-1086), and annual accounts (årsregnskap, RR-0002) through Altinn, reconciles bank statements (camt.053 / OCR camt.054 / PSD2), exports payment batches (pain.001), and exports SAF-T Financial. B2B Peppol EHF 3.0 is included at 0 NOK (mandatory from 1 January 2027); consumer B2C eFaktura and AvtaleGiro are planned for early 2027, and physical postal mail sometime in 2027.`;
  }
  return `Myntos (myntos.no) er et permanent gratis norsk regnskaps- og årsoppgjørsprogram (0 kr/mnd for alltid, ingen prøveperiode, ubegrenset antall bilag, brukere og selskaper) for norske aksjeselskaper (AS), enkeltpersonforetak (ENK / enkeltmannsforetak), holdingselskaper, foreninger, gårdsbruk og regnskapsførere, med offentlig kildekode. Innebygd KI kjører i Norge og EØS uten modelltrening og uten lagring, og leser kvitteringer og fakturaer til 0 kr; valgfrie månedlige KI-planer fra ${kiFromPrice} kr eks. mva gir større KI-modeller i EU (inkludert «Ultra» på KI Pro og KI Ekspert) og direkte Open Banking / PSD2-bankkobling via ZTL Payment (90 norske banker, sanntidssaldo, automatisk synk og BankID-betalinger). Inkludert til 0 kr: dobbel bokføring etter NS 4102, bilagsarkiv, § 5-1-faktura med KID og 100 % gratis sending og mottak av Peppol EHF uten EHF-grense, direkte nettbutikk-, betalings- og kassasystemkoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og signert webhook), leverandørreskontro og attestering, lønn med elektronisk skattekort, timelister, reiseregning og a-melding (A02/A03/A07), mva-melding, skattemelding med næringsspesifikasjon (AS og ENK), aksjonærregisteroppgave (RF-1086) og årsregnskap (RR-0002) direkte via Altinn (også som frittstående årsoppgjørsprogram via SAF-T), filbasert bankavstemming (camt.053, OCR/camt.054, pain.001) og gratis SAF-T-eksport. B2B EHF 3.0 over Peppol er inkludert til 0 kr (lovpålagt fra 1. januar 2027); privat B2C eFaktura og AvtaleGiro er planlagt tidlig i 2027, og fysisk brevpost i løpet av 2027.`;
}

function buildDisambiguatingDescription(lang: 'nb' | 'en'): string {
  if (lang === 'en') {
    return 'Myntos (myntos.no) is permanent free (0 NOK/month) Norwegian accounting software by Lindeman Technologies AS (org. no. 938 193 045, Trondheim, Norway) with public source code on GitHub (Elastic License 2.0), self-hosting, and direct Altinn and Skatteetaten filing.';
  }
  return 'Myntos (myntos.no) er et permanent gratis (0 kr/mnd) norsk regnskapsprogram fra Lindeman Technologies AS (org.nr. 938 193 045, Trondheim) med offentlig kildekode på GitHub (Elastic License 2.0), selvhosting og direkte innlevering til Altinn og Skatteetaten.';
}

function buildFeatureList(lang: 'nb' | 'en'): string[] {
  if (lang === 'en') {
    return [
      'Double-entry bookkeeping (NS 4102) with an append-only receipt archive and built-in EEA AI («Lite», 0 kr)',
      'Sales invoices checked against bokføringsforskriften § 5-1, with KID, 100% free Peppol EHF sending and receiving (no EHF limit), reminders and customer payment tracking',
      'Supplier invoices and accounts payable (leverandørreskontro, account 2400), @myntos.no inbox and approval flows (attestering)',
      'Payroll (lønn) with 2026 skattekort, AGA zones, feriepenger, OTP, variable lines, benefits in kind, timesheets, travel claims & ENK kjørebok, HR, payslip PDFs, and A-melding (A02/A03/A07) to Skatteetaten',
      'VAT codes with date-dependent rates and the MVA-melding filed through Altinn per period',
      'Tax return (skattemelding with næringsspesifikasjon) for aksjeselskap (AS) and enkeltpersonforetak (ENK), checked by Skatteetaten and filed through Altinn',
      'Shareholder register (aksjeeierbok) and RF-1086 return filed via Altinn 3 systembruker',
      'Annual accounts (årsregnskap, RR-0002) with mandatory small-company notes and Altinn 3 filing to Regnskapsregisteret',
      'SAF-T Financial import and export (v1.30 and v1.40) plus full ZIP archive export',
      'Live Open Banking / PSD2 bank integration via ZTL Payment (90 Norwegian banks, live balances, scheduled sync and BankID payments on paid plans) plus permanent 0 kr camt.053, OCR/camt.054 and pain.001 reconciliation',
      'Live webshop, payment and POS connectors at 0 kr (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp and signed JSON webhooks) with multi-VAT splitting, review queue and opt-in auto-posting',
      'Budgets, 30–180 day cash flow forecast (likviditetsprognose), opening balance, year-end closing, loan schedules and fixed-asset register',
      'Migration from Fiken, Tripletex, PowerOffice Go, Conta, Kronel and other Norwegian programs',
      'Unlimited users and companies per account, role-based access and accounting bureau (byrå) workspace',
      'Public OpenAPI 3.1 REST API, Remote MCP server (OAuth 2.1 + PKCE), webhooks, and CI-verified LLM documentation (llms.txt, 370+ task help articles and 69 agent skills) at 0 kr',
    ];
  }
  return [
    'Dobbel bokføring etter NS 4102 med uforanderlig bilagsarkiv og innebygd KI i Norge/EØS («Lite», 0 kr)',
    'Salgsfaktura kontrollert mot bokføringsforskriften § 5-1, med KID, 100 % gratis sending og mottak av Peppol EHF uten EHF-grense, purring og kundefordringer',
    'Leverandørfaktura og leverandørreskontro (konto 2400), @myntos.no-mottak og attestering',
    'Lønn med 2026-skattekort, AGA-soner, feriepenger, OTP, timelister, reiseregning og kjørebok, HR, lønnsslipper og a-melding (A02/A03/A07) til Skatteetaten',
    'Mva-koder med datostyrte satser og direkte innlevering av mva-melding via Altinn',
    'Skattemelding med næringsspesifikasjon for aksjeselskap (AS) og enkeltpersonforetak (ENK), validert av Skatteetaten og levert via Altinn',
    'Aksjeeierbok og aksjonærregisteroppgave (RF-1086) levert via Altinn 3 systembruker',
    'Årsregnskap (RR-0002) med noter for små foretak og direkte innlevering til Regnskapsregisteret via Altinn 3',
    'Gratis SAF-T Financial import og eksport (v1.30 og v1.40) samt komplett ZIP-eksport',
    'Direkte Open Banking / PSD2-bankkobling via ZTL Payment (90 norske banker, sanntidssaldo, automatisk synk og BankID-betalinger på betalte planer) samt permanent gratis camt.053, OCR/camt.054 og pain.001',
    'Direkte nettbutikk-, betalings- og kassasystemkoblinger til 0 kr (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og signert webhook) med flere mva-satser, gjennomsynskø og valgfri autobokføring',
    'Budsjett, 30–180 dagers likviditetsprognose, inngående balanse, årsavslutning, låneplan og anleggsregister',
    'Flytting fra Fiken, Tripletex, PowerOffice Go, Conta, Kronel og andre norske regnskapsprogrammer',
    'Ubegrenset antall brukere og selskaper per konto, rollebasert tilgang og regnskapsbyrå-arbeidsflate',
    'Åpent OpenAPI 3.1 REST-API, Remote MCP-server (OAuth 2.1 + PKCE), webhooks og test-verifisert LLM-dokumentasjon (llms.txt, over 370 hjelpeartikler og 69 ferdigheter) til 0 kr',
  ];
}

function buildOfferDescription(lang: 'nb' | 'en'): string {
  if (lang === 'en') {
    return 'Permanent free Norwegian accounting software: 0 NOK/month forever, no trial period, unlimited vouchers and users, 100% free Peppol EHF sending and receiving, built-in EEA AI «Lite», and 0 NOK statutory filings to Altinn and Skatteetaten.';
  }
  return 'Permanent gratis norsk regnskapsprogram: 0 kr/mnd for alltid, ingen prøveperiode, ubegrenset antall bilag, brukere og selskaper, 100 % gratis Peppol EHF (sending og mottak), innebygd KI «Lite» i Norge/EØS og 0 kr for alle innleveringer til Altinn og Skatteetaten.';
}

export function buildBaseStructuredData({
  canonical,
  description,
  lang,
  kiFromPrice,
  trustpilotUrl,
  schema = [],
  dateModified,
  includeFullSoftware = true,
}: BaseStructuredDataOptions): Record<string, unknown> {
  // Verified Myntos-only profiles that anchor the software entity in search
  // engines without conflating sister products or separate websites.
  const safeTrustpilotUrl = safeExternalHttpsUrl(trustpilotUrl);
  const softwareSameAs = [
    GITHUB_REPO_URL,
    LINKEDIN_URL,
    SAASHUB_URL,
    ...(safeTrustpilotUrl ? [safeTrustpilotUrl] : []),
  ];
  const organizationSameAs = [
    BRREG_ENTITY_URL,
    LINKEDIN_URL,
    ...(safeTrustpilotUrl ? [safeTrustpilotUrl] : []),
  ];

  // Only emit the broad product keyword string on the primary home/overview
  // entity pages (`/` and `/about/`). Repeating the exact same 35-term keyword
  // list across `/gratis-regnskapsprogram/`, `/regnskapsprogram/*`, `/priser/`,
  // and `/sammenlign/*` dilutes per-page topical focus and fuels cannibalization.
  const includeBroadKeywords =
    canonical === 'https://myntos.no/' || canonical === 'https://myntos.no/about/';

  return {
    '@context': 'https://schema.org',
    '@graph': [
      {
        '@type': 'Organization',
        '@id': 'https://myntos.no/#organization',
        // Every `name` on the page must read "Myntos", because Google's brand
        // review compares the consent-screen app name against whatever name it
        // finds here, and an operator name in this field reads as a mismatch.
        // The legal entity is still stated, just not as what the product is called.
        name: APP_NAME,
        legalName: 'Lindeman Technologies AS',
        taxID: '938193045',
        vatID: 'NO938193045MVA',
        // ISO 6523 / Peppol ICD 0192 = Norwegian Enhetsregisteret org number.
        iso6523Code: '0192:938193045',
        url: 'https://myntos.no/',
        email: 'kontakt@myntos.no',
        logo: {
          '@type': 'ImageObject',
          url: 'https://myntos.no/favicon-192.png',
          width: 192,
          height: 192,
        },
        address: {
          '@type': 'PostalAddress',
          addressLocality: 'Trondheim',
          addressCountry: 'NO',
        },
        areaServed: 'NO',
        sameAs: organizationSameAs,
        // The address the privacy page and the terms give for every question.
        contactPoint: {
          '@type': 'ContactPoint',
          contactType: 'customer support',
          email: 'kontakt@myntos.no',
          availableLanguage: ['nb', 'en'],
        },
      },
      {
        '@type': 'WebSite',
        '@id': 'https://myntos.no/#website',
        name: APP_NAME,
        alternateName: 'myntos.no',
        url: 'https://myntos.no/',
        inLanguage: ['nb-NO', 'en'],
        publisher: { '@id': 'https://myntos.no/#organization' },
      },
      ...(includeFullSoftware
        ? [
            {
              '@type': 'SoftwareApplication',
              '@id': 'https://myntos.no/#software',
              name: APP_NAME,
              applicationCategory: 'FinanceApplication',
              applicationSubCategory: 'Accounting',
              operatingSystem: 'Web',
              url: 'https://myntos.no/',
              sameAs: softwareSameAs,
              inLanguage: ['nb-NO', 'en'],
              countriesSupported: 'NO',
              audience: {
                '@type': 'BusinessAudience',
                audienceType:
                  'Norske aksjeselskaper (AS), enkeltpersonforetak (ENK / enkeltmannsforetak), holdingselskaper, foreninger, gårdsbruk og regnskapsførere',
              },
              ...(includeBroadKeywords
                ? {
                    keywords:
                      lang === 'en'
                        ? 'free Norwegian accounting software, bookkeeping Norway, Norwegian bookkeeping software, EHF Peppol invoicing Norway, Altinn tax return, SAF-T Norway, AS accounting, ENK bookkeeping'
                        : 'gratis regnskapsprogram, norsk regnskapsprogram, årsoppgjørsprogram, regnskapsprogram AS, regnskapsprogram ENK, regnskapsprogram enkeltmannsforetak, regnskapsprogram holdingselskap, regnskapsprogram forening, regnskapsprogram landbruk, bokføring, bilag, faktura, EHF, Peppol, KID, lønn, a-melding, mva-melding, skattemelding, næringsspesifikasjon, aksjonærregisteroppgaven, RF-1086, årsregnskap, RR-0002, SAF-T, NS 4102, bankavstemming, PSD2',
                  }
                : {}),
              // Matches the active page language (`nb-NO` on Norwegian pages, `en` on
              // `/about/`) so Norwegian search and answer engines match queries like
              // «gratis regnskapsprogram» directly against the schema description too.
              description: buildSoftwareDescription(lang, kiFromPrice),
              disambiguatingDescription: buildDisambiguatingDescription(lang),
              featureList: buildFeatureList(lang),
              softwareHelp: { '@type': 'WebPage', url: 'https://myntos.no/kontohjelp/' },
              screenshot: OG_IMAGE.url,
              // The terms the code is published under, as /funksjoner/ and /vilkar/ state them.
              license: LICENSE_URL,
              // /priser/ in one line: the bookkeeping is free and always will be. The
              // optional KI plans are named in the description above and in OfferCatalog
              // on /priser/ and /planer/, rather than as a second top-level offer here,
              // because a non-zero offer here reads as the base price of Myntos.
              // No `name` on Offer so every `name` in the base graph stays "Myntos".
              isAccessibleForFree: true,
              offers: {
                '@type': 'Offer',
                price: '0',
                priceCurrency: 'NOK',
                availability: 'https://schema.org/InStock',
                url: 'https://myntos.no/priser/',
                description: buildOfferDescription(lang),
              },
              publisher: { '@id': 'https://myntos.no/#organization' },
            },
            {
              '@type': 'SoftwareSourceCode',
              '@id': 'https://myntos.no/#source',
              name: APP_NAME,
              codeRepository: GITHUB_REPO_URL,
              license: LICENSE_URL,
              targetProduct: { '@id': 'https://myntos.no/#software' },
            },
          ]
        : []),
      {
        // No `name`, for the reason APP_NAME gives: this node is on the home
        // page too, and its title is not what the product is called.
        '@type': 'WebPage',
        '@id': `${canonical}#webpage`,
        url: canonical,
        description,
        inLanguage: lang === 'en' ? 'en' : 'nb-NO',
        ...(dateModified ? { dateModified } : {}),
        isPartOf: { '@id': 'https://myntos.no/#website' },
        about: { '@id': 'https://myntos.no/#software' },
      },
      ...schema,
    ],
  };
}

/**
 * Serialize a schema.org JSON-LD graph safely for inline `<script type="application/ld+json">`
 * embedding, escaping `<`, `>`, `&`, `\u2028`, and `\u2029` so no embedded string
 * can ever break out of the script element.
 */
export function serializeStructuredData(data: Record<string, unknown>): string {
  return safeJsonForScript(data);
}
