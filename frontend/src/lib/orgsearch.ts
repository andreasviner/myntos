/**
 * Structured directory and instant relevance-ranked search for `/organisasjon/`
 * («Innstillinger for selskapet»).
 *
 * Keeps all searchable settings metadata, tab routing, optional disclosure
 * targets, availability filters, and bilingual (nb + en) keyword matching in a
 * pure module so every search behavior is directly unit-tested with Vitest.
 */

import { normaliseSearchText as normalise } from './format';
import { isEnglish } from './i18n';

export type OrgTab = 'oppsett' | 'selskap' | 'tilpasning' | 'tilgang' | 'tilkoblinger';

export type OrgFocusTarget = 'ki-invite';

/**
 * Parse the optional `?focus=...` query parameter on `/organisasjon/`.
 * Recognises `ki-invite` (case-insensitive) so external links can draw
 * immediate visual focus to «Inviter en KI» under Tilgang.
 */
export function parseOrgFocusParam(search: string): OrgFocusTarget | null {
  const raw = new URLSearchParams(search).get('focus')?.trim().toLowerCase();
  if (raw === 'ki-invite') return 'ki-invite';
  return null;
}

/** Resolve which tab owns a `?focus=` target when no URL hash overrides it. */
export function tabForOrgFocus(focus: OrgFocusTarget | null): OrgTab | null {
  if (focus === 'ki-invite') return 'tilgang';
  return null;
}

export interface OrgSearchVisibility {
  hasOrgnr: boolean;
  kiAvailable: boolean;
  altinnAvailable: boolean;
  efakturaAvailable: boolean;
  bankAvailable: boolean;
  canDeleteCompany: boolean;
  canManageIntegrations: boolean;
  /** Optional: hide connections, registry, and data-sharing settings for practice test companies. */
  isTestCompany?: boolean;
  /** Optional: hide AI agent key management when the caller lacks agent/member access. */
  canSeeAgents?: boolean;
}

export interface OrgSearchItem {
  id: string;
  titleNb: string;
  titleEn: string;
  subtitleNb: string;
  subtitleEn: string;
  /** Target tab on `/organisasjon/`, or null when the item opens another page. */
  tab: OrgTab | null;
  /** Element id to scroll to and briefly highlight inside `/organisasjon/`. */
  anchorId?: string;
  /** Optional `<details>` element id to auto-open on jump (e.g. PDF layout or IMAP). */
  openDetailsId?: string;
  /** Optional external page href when the setting lives on a dedicated page. */
  href?: string;
  keywordsNb: string;
  keywordsEn: string;
  /** Optional availability gate so unavailable integrations/actions never appear. */
  isVisible?: (state: OrgSearchVisibility) => boolean;
}

export interface OrgSearchMatch {
  item: OrgSearchItem;
  title: string;
  subtitle: string;
  badge: string;
  isExternal: boolean;
}

export const ORG_TAB_LABELS: Readonly<Record<OrgTab, { nb: string; en: string }>> = {
  oppsett: { nb: 'Oppsett', en: 'Setup' },
  selskap: { nb: 'Selskapet', en: 'The company' },
  tilpasning: { nb: 'Tilpasning', en: 'Customisation' },
  tilgang: { nb: 'Tilgang', en: 'Access' },
  tilkoblinger: { nb: 'Tilkoblinger', en: 'Connections' },
};

/**
 * Resolve any `/organisasjon/#...` hash (including legacy anchors like `#ki`,
 * `#efaktura`, `#enhetsregisteret`, `#logo`) to its owning tab.
 */
export function tabForOrgHash(rawHash: string): OrgTab | null {
  const key = rawHash.replace(/^#/, '').toLowerCase();
  switch (key) {
    case 'oppsett':
      return 'oppsett';
    case 'selskap':
    case 'konto':
    case 'kontoer':
    case 'kontonummer':
    case 'eierskap':
    case 'enhetsregisteret':
    case 'register':
    case 'datadeling':
    case 'slett-selskap':
      return 'selskap';
    case 'tilpasning':
    case 'customisation':
    case 'customization':
    case 'logo':
    case 'selskap-logo':
    case 'logo-layout':
    case 'utseende':
    case 'epost-utseende':
    case 'nummerserie':
    case 'fakturanummer':
    case 'kid':
    case 'ocr':
    case 'purreplan':
    case 'ki':
    case 'landbruk':
      return 'tilpasning';
    case 'tilgang':
    case 'medlemmer':
    case 'agenter':
    case 'integrasjoner':
      return 'tilgang';
    case 'tilkoblinger':
    case 'altinn':
    case 'efaktura':
    case 'peppol':
    case 'bankintegrasjon':
    case 'bankkobling':
    case 'bankgebyr':
    case 'bank-fee-panel':
    case 'ki-epost':
    case 'epost':
    case 'tredjepart':
    case 'nettbutikk':
    case 'kassasystem':
    case 'koblinger':
    case 'shopify':
    case 'woocommerce':
    case 'stripe':
    case 'vipps':
    case 'klarna':
    case 'zettle':
    case 'sumup':
      return 'tilkoblinger';
    default:
      return null;
  }
}

/**
 * Resolve a hash fragment to the DOM element id to scroll into view inside
 * `/organisasjon/`, or null when the hash targets the top of a tab.
 */
export function subAnchorIdForOrgHash(rawHash: string): string | null {
  const rawKey = rawHash.replace(/^#/, '').toLowerCase();
  switch (rawKey) {
    case 'konto':
    case 'kontoer':
    case 'kontonummer':
      return 'selskap-kontoer';
    case 'eierskap':
      return 'eierskap';
    case 'enhetsregisteret':
    case 'register':
      return 'register';
    case 'datadeling':
      return 'datadeling';
    case 'slett-selskap':
      return 'slett-selskap';
    case 'logo':
    case 'selskap-logo':
      return 'selskap-logo';
    case 'logo-layout':
    case 'utseende':
      return 'utseende';
    case 'epost-utseende':
      return 'epost-utseende';
    case 'nummerserie':
    case 'fakturanummer':
      return 'nummerserie';
    case 'kid':
    case 'ocr':
      return 'kid';
    case 'purreplan':
      return 'purreplan';
    case 'ki':
      return 'ki';
    case 'landbruk':
      return 'landbruk';
    case 'agenter':
      return 'agenter';
    case 'integrasjoner':
      return 'integrasjoner';
    case 'altinn':
      return 'altinn';
    case 'efaktura':
    case 'peppol':
      return 'efaktura';
    case 'bankintegrasjon':
    case 'bankkobling':
      return 'bankintegrasjon';
    case 'bankgebyr':
    case 'bank-fee-panel':
      return 'bank-fee-panel';
    case 'ki-epost':
    case 'epost':
      return 'ki-epost';
    case 'tredjepart':
    case 'nettbutikk':
    case 'kassasystem':
    case 'koblinger':
    case 'shopify':
    case 'woocommerce':
    case 'stripe':
    case 'vipps':
    case 'klarna':
    case 'zettle':
    case 'sumup':
      return 'tredjepart';
    default:
      return null;
  }
}

export const ORG_SEARCH_ITEMS: readonly OrgSearchItem[] = [
  // --- Oppsett ---
  {
    id: 'oppsett',
    titleNb: 'Oppsett for selskapet',
    titleEn: 'Company setup checklist',
    subtitleNb: 'Sjekkliste for bankkonto, adresse, firmalogo, eierskap, e-faktura og bank.',
    subtitleEn: 'Checklist for bank account, address, logo, ownership, e-invoicing, and bank.',
    tab: 'oppsett',
    anchorId: 'oppsett',
    keywordsNb: 'oppsett sjekkliste kom i gang onboarding status fremdrift avansert oppsett',
    keywordsEn: 'setup checklist onboarding getting started progress advanced setup',
  },
  {
    id: 'ext-faste-fakturaer-oppsett',
    titleNb: 'Oppsett for faste fakturaer',
    titleEn: 'Recurring invoice setup',
    subtitleNb: 'Velg svaradresse, blindkopi (BCC) og standard leveringsmåte under Faktura → Innstillinger.',
    subtitleEn: 'Configure reply-to email, blind copy (BCC), and default delivery channel under Invoices → Settings.',
    tab: null,
    href: '/faktura/#innstillinger-faste',
    keywordsNb:
      'faste fakturaer abonnement planlagte fakturaer svaradresse svar til blindkopi bcc avansert oppsett automatisk utsending',
    keywordsEn:
      'recurring invoices subscriptions planned invoices reply-to blind copy bcc advanced setup automatic sending',
  },

  // --- Selskapet ---
  {
    id: 'selskap-detaljer',
    titleNb: 'Selskapsopplysninger, adresse og mva',
    titleEn: 'Company details, address, and VAT',
    subtitleNb: 'Navn, organisasjonsnummer, adresse, mva-registrering, Foretaksregisteret og første regnskapsår.',
    subtitleEn: 'Name, organisation number, address, VAT registration, Foretaksregisteret, and first financial year.',
    tab: 'selskap',
    anchorId: 'selskap',
    keywordsNb:
      'selskap navn orgnr organisasjonsnummer adresse postnummer sted mva merverdiavgift foretaksregisteret første regnskapsår abonnement rolle næring',
    keywordsEn:
      'company name orgnr organisation number address postal code city vat registration foretaksregisteret first financial year plan role industry',
  },
  {
    id: 'selskap-kontoer',
    titleNb: 'Kontonummer og bankkontoer',
    titleEn: 'Bank account numbers',
    subtitleNb: 'Hovedkonto, driftskonto, skattetrekkskonto, IBAN, BIC/SWIFT og OCR-status.',
    subtitleEn: 'Primary account, operating account, tax withholding account, IBAN, BIC/SWIFT, and OCR status.',
    tab: 'selskap',
    anchorId: 'selskap-kontoer',
    keywordsNb: 'kontonummer bankkonto hovedkonto iban bic swift skattetrekk driftskonto konto',
    keywordsEn: 'bank account number primary iban bic swift tax withholding account',
  },
  {
    id: 'eierskap',
    titleNb: 'Bekreft eierskap (ID-porten / Altinn)',
    titleEn: 'Confirm ownership (ID-porten / Altinn)',
    subtitleNb: 'Bekreft at du kan opptre for selskapet med ID-porten eller Altinn-systembruker.',
    subtitleEn: 'Confirm that you are authorised to act for the company via ID-porten or Altinn.',
    tab: 'selskap',
    anchorId: 'eierskap',
    keywordsNb: 'eierskap bekreft ubekreftet id-porten bankid altinn verifiser',
    keywordsEn: 'ownership confirm verify unverified id-porten bankid altinn',
    isVisible: (s) => s.hasOrgnr,
  },
  {
    id: 'register',
    titleNb: 'Fra Enhetsregisteret (styre og roller)',
    titleEn: 'From Enhetsregisteret (board and roles)',
    subtitleNb: 'Hent oppdaterte opplysninger fra Brønnøysundregistrene og se styre, daglig leder og revisor.',
    subtitleEn: 'Refresh data from Brønnøysundregistrene and inspect board members, CEO, and auditor.',
    tab: 'selskap',
    anchorId: 'register',
    keywordsNb:
      'enhetsregisteret brreg brønnøysund styre roller daglig leder styreleder revisor hent på nytt oppslag',
    keywordsEn:
      'enhetsregisteret brreg register board roles ceo managing director chair auditor refresh lookup',
    isVisible: (s) => s.hasOrgnr && s.isTestCompany !== true,
  },
  {
    id: 'register-alle-felt',
    titleNb: 'Alt Enhetsregisteret har om selskapet',
    titleEn: 'All fields from Enhetsregisteret',
    subtitleNb: 'Fullstendig oversikt over stiftelsesdato, næringskoder, ansatte, kommune og siste årsregnskap.',
    subtitleEn: 'Complete registry dump: founding date, industry codes, employees, municipality, and filings.',
    tab: 'selskap',
    anchorId: 'register',
    openDetailsId: 'register-mer',
    keywordsNb: 'enhetsregisteret detaljer stiftet kommune næringskode binæring ansatte sektor',
    keywordsEn: 'enhetsregisteret details founded municipality industry code employees sector',
    isVisible: (s) => s.hasOrgnr && s.isTestCompany !== true,
  },
  {
    id: 'datadeling',
    titleNb: 'Del data for å forbedre Myntos',
    titleEn: 'Share data to improve Myntos',
    subtitleNb: 'Velg om selskapet deler ingenting, bruksstatistikk, anonymiserte rettelser eller bilag.',
    subtitleEn: 'Choose whether the company shares nothing, usage stats, anonymised corrections, or receipts.',
    tab: 'selskap',
    anchorId: 'datadeling',
    keywordsNb: 'datadeling personvern del data forbedre statistikk anonymisert bilag',
    keywordsEn: 'data sharing privacy telemetry analytics anonymised receipts',
    isVisible: (s) => s.isTestCompany !== true,
  },
  {
    id: 'slett-selskap',
    titleNb: 'Slett selskapet',
    titleEn: 'Delete the company',
    subtitleNb: 'Lås eller slett selskapet fra Myntos etter bokføringslovens femårsregel.',
    subtitleEn: 'Lock or delete the company from Myntos in line with the 5-year retention law.',
    tab: 'selskap',
    anchorId: 'slett-selskap',
    keywordsNb: 'slett selskap avslutt avvikle steng fjerne regnskap',
    keywordsEn: 'delete company close remove wind up books',
    isVisible: (s) => s.canDeleteCompany,
  },

  // --- Tilpasning ---
  {
    id: 'logo',
    titleNb: 'Firmalogo på faktura og i selskapsvelgeren',
    titleEn: 'Company logo on invoices and switcher',
    subtitleNb: 'Last opp, bytt eller fjern firmalogo (PNG, JPEG eller WebP, maks 2 MB).',
    subtitleEn: 'Upload, replace, or remove the company logo (PNG, JPEG, or WebP, max 2 MB).',
    tab: 'tilpasning',
    anchorId: 'selskap-logo',
    keywordsNb: 'logo firmalogo bilde png jpeg webp faktura tilbud purring selskapsvelger profilbilde',
    keywordsEn: 'logo company logo image png jpeg webp invoice quote reminder switcher branding',
  },
  {
    id: 'logo-layout',
    titleNb: 'Utforming på PDF-toppen (logoplassering)',
    titleEn: 'PDF header layout (logo placement)',
    subtitleNb: 'Velg ved siden av navn, over navn, kun logo øverst eller ingen logo på PDF.',
    subtitleEn: 'Choose beside name, above name, logo only at top, or no logo on PDFs.',
    tab: 'tilpasning',
    anchorId: 'utseende',
    openDetailsId: 'utseende',
    keywordsNb: 'logo plassering utforming pdf topp ved siden av navn over navn kun logo ingen logo',
    keywordsEn: 'logo layout placement pdf header beside name above name logo only no logo',
  },
  {
    id: 'utseende',
    titleNb: 'Utseende på faktura-PDF',
    titleEn: 'Invoice PDF style',
    subtitleNb: 'Velg standard fakturamal og se live eksempelfaktura: Standard, Moderne, Klassisk, Minimalistisk eller Kontrast.',
    subtitleEn: 'Pick default invoice look and preview a sample PDF: Standard, Modern, Classic, Minimalist, or Contrast.',
    tab: 'tilpasning',
    anchorId: 'utseende',
    keywordsNb:
      'utseende faktura pdf mal design stil standard moderne klassisk minimalistisk kontrast farge seriff eksempel forhåndsvisning',
    keywordsEn:
      'invoice pdf style template design look standard modern classic minimalist contrast colour serif example sample preview',
  },
  {
    id: 'epost-utseende',
    titleNb: 'Utseende på e-post (stil og firmalogo)',
    titleEn: 'Email appearance (style and company logo)',
    subtitleNb:
      'Velg stil og plassering av firmalogo på utgående faktura-, tilbuds- og purrings-e-poster, med forhåndsvisning.',
    subtitleEn:
      'Pick style and company logo placement for outgoing invoice, quote, and reminder emails, with live preview.',
    tab: 'tilpasning',
    anchorId: 'epost-utseende',
    openDetailsId: 'epost-utseende',
    keywordsNb:
      'utseende e-post epost epostutseende e-postutseende mail logo firmalogo plassering design stil standard moderne klassisk minimalistisk kontrast eksempel forhåndsvisning',
    keywordsEn:
      'email mail style appearance logo placement header design standard modern classic minimalist contrast example sample preview',
  },
  {
    id: 'nummerserie',
    titleNb: 'Fakturanummerering og nummerserie',
    titleEn: 'Invoice numbering and number series',
    subtitleNb: 'Velg ÅÅÅÅ-XXXX eller fortløpende nummer, antall sifre, skilletegn og neste løpenummer.',
    subtitleEn: 'Choose YYYY-XXXX or sequential numbering, digit count, separator, and next number.',
    tab: 'tilpasning',
    anchorId: 'nummerserie',
    keywordsNb:
      'fakturanummer fakturanummerering nummerserie løpenummer årstall fortløpende sifre bindestrek skilletegn startnummer',
    keywordsEn:
      'invoice number numbering series sequence yearly sequential digits hyphen separator starting number',
  },
  {
    id: 'kid',
    titleNb: 'KID- og OCR-innstillinger',
    titleEn: 'KID and OCR settings',
    subtitleNb: 'Styr OCR-avtale, KID-stil, fast eller variabel lengde (4–25 siffer) og Modulus 10 / 11.',
    subtitleEn: 'Configure OCR agreement, KID style, fixed or variable length (4–25 digits), and Modulus 10 / 11.',
    tab: 'tilpasning',
    anchorId: 'kid',
    keywordsNb:
      'kid ocr avtale lengde maks lengde stil format modulus mod10 mod11 kontrollsiffer nets dnb sparebank1 betalingsreferanse unik uten mønster tilfeldig',
    keywordsEn:
      'kid ocr agreement length max length style format modulus mod10 mod11 check digit nets payment reference unique no pattern random',
  },
  {
    id: 'purreplan',
    titleNb: 'Automatisk purreplan',
    titleEn: 'Automatic payment reminder schedule',
    subtitleNb: 'Angi dager for betalingspåminnelse, formell purring med gebyr, inkassovarsel og rente.',
    subtitleEn: 'Configure days for payment reminder, formal dunning fee, debt-collection notice, and interest.',
    tab: 'tilpasning',
    anchorId: 'purreplan',
    keywordsNb:
      'purreplan purring betalingspåminnelse inkasso inkassovarsel purregebyr forsinkelsesrente forfall',
    keywordsEn:
      'reminder schedule dunning purring debt collection inkasso late fee default interest overdue',
  },
  {
    id: 'ki',
    titleNb: 'KI i Myntos (slå KI av eller på)',
    titleEn: 'AI in Myntos (turn AI on or off)',
    subtitleNb: 'Styr om innebygd KI brukes for bilagslesing, KI-chat og dyp analyse, med lenker til KI-planer og Kronel.',
    subtitleEn: 'Control built-in AI for receipt reading, AI chat, and deep analysis, with links to AI plans and Kronel.',
    tab: 'tilpasning',
    anchorId: 'ki',
    keywordsNb:
      'ki ai kunstig intelligens slå av slå på løynd planer ultra egen ki-backend kronel uten ki',
    keywordsEn: 'ai artificial intelligence turn off turn on toggle loynd plans ultra custom backend kronel',
    isVisible: (s) => s.kiAvailable,
  },
  {
    id: 'landbruk',
    titleNb: 'Bransjetillegg: Landbruk',
    titleEn: 'Industry add-on: Farming',
    subtitleNb: 'Slå landbrukskontoplan (NIBIO), melke- og slakteoppgjør og gårdens årsoppgjør av eller på.',
    subtitleEn: 'Toggle the NIBIO farm chart of accounts, milk/slaughter settlements, and farm year-end tools.',
    tab: 'tilpasning',
    anchorId: 'landbruk',
    keywordsNb: 'landbruk gård jordbruk skogbruk nibio tillegg næringskode buskap tine nortura',
    keywordsEn: 'farming agriculture forestry farm addon nibio livestock industry code',
    isVisible: (s) => s.hasOrgnr,
  },

  // --- Tilgang ---
  {
    id: 'medlemmer',
    titleNb: 'Medlemmer og invitasjoner',
    titleEn: 'Members and invitations',
    subtitleNb: 'Inviter kolleger, regnskapsfører, revisor eller ansatte, og endre roller.',
    subtitleEn: 'Invite colleagues, bookkeepers, auditors, or employees, and manage roles.',
    tab: 'tilgang',
    anchorId: 'tilgang',
    keywordsNb: 'tilgang medlemmer brukere inviter kollega rolle eier administrator medlem leser revisor ansatt',
    keywordsEn: 'access members users invite colleague role owner admin member viewer auditor employee',
  },
  {
    id: 'agenter',
    titleNb: 'KI-agenter og API-nøkler',
    titleEn: 'AI agents and API keys',
    subtitleNb: 'Inviter egen KI-assistent (Claude, ChatGPT, lokal modell) eller et program via API.',
    subtitleEn: 'Connect your own AI assistant (Claude, ChatGPT, local model) or script via API.',
    tab: 'tilgang',
    anchorId: 'agenter',
    keywordsNb: 'ki-agent api nøkkel inviter en ki claude chatgpt mcp token tilgang',
    keywordsEn: 'ai agent api key invite an ai claude chatgpt mcp token access',
    isVisible: (s) => s.canSeeAgents !== false,
  },
  {
    id: 'integrasjoner',
    titleNb: 'Integrasjonsnøkler (server til server)',
    titleEn: 'Integration keys (server to server)',
    subtitleNb: 'IP-begrensede nøkler som lar nettbutikk eller abonnementssystem sende faktura automatisk.',
    subtitleEn: 'IP-restricted keys allowing a webshop or billing server to issue and send invoices automatically.',
    tab: 'tilgang',
    anchorId: 'integrasjoner',
    keywordsNb: 'integrasjon integrasjonsnøkkel server nettbutikk ip-adresse automatisk faktura',
    keywordsEn: 'integration key server webshop ip address automated invoicing',
    isVisible: (s) => s.canManageIntegrations,
  },

  // --- Tilkoblinger ---
  {
    id: 'altinn',
    titleNb: 'Altinn-tilkobling (systembruker)',
    titleEn: 'Altinn connection (system user)',
    subtitleNb: 'Gi Myntos systembrukertilgang i Altinn for skattekort, frister, a-melding, RF-1086 og årsregnskap.',
    subtitleEn: 'Grant Myntos an Altinn system user for tax cards, deadlines, A-melding, RF-1086, and annual accounts.',
    tab: 'tilkoblinger',
    anchorId: 'altinn',
    keywordsNb: 'altinn systembruker skatteetaten maskinporten rf-1086 årsregnskap skattekort a-melding nav',
    keywordsEn: 'altinn system user skatteetaten maskinporten rf-1086 annual accounts tax card a-melding nav',
    isVisible: (s) => s.altinnAvailable && s.isTestCompany !== true,
  },
  {
    id: 'efaktura',
    titleNb: 'E-faktura (Peppol / EHF)',
    titleEn: 'E-invoicing (Peppol / EHF)',
    subtitleNb: 'Registrer selskapet for sending og mottak av EHF-fakturaer i Peppol-nettverket (ELMA).',
    subtitleEn: 'Register the company to send and receive EHF e-invoices on the Peppol network (ELMA).',
    tab: 'tilkoblinger',
    anchorId: 'efaktura',
    keywordsNb: 'e-faktura efaktura ehf peppol elma sending mottak elektronisk faktura',
    keywordsEn: 'e-invoice e-invoicing ehf peppol elma sending receiving electronic invoice',
    isVisible: (s) => s.efakturaAvailable && s.isTestCompany !== true,
  },
  {
    id: 'bankintegrasjon',
    titleNb: 'Bankintegrasjon (PSD2 / Open Banking)',
    titleEn: 'Bank integration (PSD2 / Open Banking)',
    subtitleNb: 'Koble til bank med BankID for sanntidssaldo, automatisk kontoutskriftssynk og direkte betaling.',
    subtitleEn: 'Connect banks with BankID for live balances, automatic bank statement sync, and direct payments.',
    tab: 'tilkoblinger',
    anchorId: 'bankintegrasjon',
    keywordsNb: 'bankintegrasjon bankkobling psd2 open banking ztl bankid samtykke synk saldo betaling',
    keywordsEn: 'bank integration connection psd2 open banking ztl bankid consent sync balance payment',
    isVisible: (s) => s.bankAvailable && s.isTestCompany !== true,
  },
  {
    id: 'bankgebyr',
    titleNb: 'Priser og gebyravtale for bankbetalinger',
    titleEn: 'Pricing and fee agreement for bank payments',
    subtitleNb: 'Se transaksjonspriser, påløpte gebyrer og godkjenn vilkår for direkte bankbetalinger.',
    subtitleEn: 'Review per-payment prices, accrued fees, and accept terms for direct bank payments.',
    tab: 'tilkoblinger',
    anchorId: 'bank-fee-panel',
    keywordsNb: 'bankgebyr gebyravtale pris betaling ztl psd2 vilkår godta',
    keywordsEn: 'bank fee agreement pricing payment ztl psd2 terms accept',
    isVisible: (s) => s.bankAvailable && s.isTestCompany !== true,
  },
  {
    id: 'ki-epost',
    titleNb: 'Tilkoblet e-post for KI (Outlook / IMAP)',
    titleEn: 'Connected email for AI (Outlook / IMAP)',
    subtitleNb: 'Koble til delt selskapse-postboks med ren lesetilgang for Myntos KI.',
    subtitleEn: 'Connect a shared company mailbox with read-only access for Myntos AI.',
    tab: 'tilkoblinger',
    anchorId: 'ki-epost',
    keywordsNb:
      'e-post epost postboks innboks outlook microsoft 365 imap domeneshop gmail icloud ki-epost',
    keywordsEn: 'email mailbox inbox outlook microsoft 365 imap gmail icloud ai email',
    isVisible: (s) => s.kiAvailable && s.isTestCompany !== true,
  },
  {
    id: 'tredjepart-koblinger',
    titleNb: 'Nettbutikk, betaling og kassasystem',
    titleEn: 'Webshop, payments, and POS',
    subtitleNb:
      'Koble til bank, nettbutikk, betalingsformidler, kassasystem eller egen webhook gratis (0 kr).',
    subtitleEn:
      'Connect a bank, webshop, payment provider, POS system, or custom webhook for 0 kr.',
    tab: 'tilkoblinger',
    anchorId: 'tredjepart',
    keywordsNb:
      'nettbutikk kassasystem pos folio shopify woocommerce stripe vipps klarna zettle sumup webhook pckasse front systems favrit mystore oppgjør z-rapport tredjepart',
    keywordsEn:
      'webshop ecommerce pos folio shopify woocommerce stripe vipps klarna zettle sumup webhook settlement z-report third party connector',
    isVisible: (s) => s.isTestCompany !== true,
  },

  // --- Snarveier til innstillinger på egne sider ---
  {
    id: 'ext-ki-backend',
    titleNb: 'Egen KI-backend (Løynd / Ollama / vLLM)',
    titleEn: 'Custom AI backend (Løynd / Ollama / vLLM)',
    subtitleNb: 'Koble til din egen Løynd-nøkkel eller selvhostet OpenAI-kompatibel KI-server.',
    subtitleEn: 'Connect your own Løynd key or self-hosted OpenAI-compatible AI server.',
    tab: null,
    href: '/utvikler/#ki-backend',
    keywordsNb: 'egen ki-backend utvikler ollama vllm løynd nøkkel selvhostet modell byo',
    keywordsEn: 'custom ai backend developer ollama vllm loynd key self-hosted model byo',
    isVisible: (s) => s.kiAvailable,
  },
  {
    id: 'ext-webhooks',
    titleNb: 'Utgående webhooks',
    titleEn: 'Outgoing webhooks',
    subtitleNb: 'Send hendelser til egne systemer når fakturaer utstedes eller bilag bokføres.',
    subtitleEn: 'Push event notifications to your own systems when invoices or vouchers change.',
    tab: null,
    href: '/webhooks/',
    keywordsNb: 'webhooks hendelser varsler api integrasjon',
    keywordsEn: 'webhooks events notifications api integration',
  },
  {
    id: 'ext-mva',
    titleNb: 'Mva-termin og meldingstype',
    titleEn: 'VAT period and filing type',
    subtitleNb: 'Endre tomånedlig/årlig mva-termin og alminnelig eller primærnæring under Mva-melding.',
    subtitleEn: 'Change bi-monthly/annual VAT period and filing category on the VAT return page.',
    tab: null,
    href: '/mva/',
    keywordsNb: 'mva termin årstermin tomånedlig primærnæring meldingstype merverdiavgift',
    keywordsEn: 'vat period annual bi-monthly filing type primary industry',
    isVisible: (s) => s.hasOrgnr,
  },
  {
    id: 'ext-kontoplan',
    titleNb: 'Kontoplan (NS 4102)',
    titleEn: 'Chart of accounts (NS 4102)',
    subtitleNb: 'Legg til kontoer, deaktiver ubrukte kontoer og merk bankkontoer.',
    subtitleEn: 'Add ledger accounts, deactivate unused accounts, and mark bank accounts.',
    tab: null,
    href: '/kontoplan/',
    keywordsNb: 'kontoplan ns4102 kontoer næringsspesifikasjon hovedbok',
    keywordsEn: 'chart of accounts ns4102 ledger accounts',
  },
  {
    id: 'ext-konto',
    titleNb: 'Din konto (språk, mørkt tema, passord og 2FA)',
    titleEn: 'Your account (language, dark mode, password, and 2FA)',
    subtitleNb: 'Personlige innstillinger for innlogging, tofaktor, passnøkkel, språk og fargetema.',
    subtitleEn: 'Personal settings for login, two-factor auth, passkeys, language, and theme.',
    tab: null,
    href: '/konto/',
    keywordsNb: 'konto passord 2fa tofaktor passnøkkel språk engelsk norsk mørk modus tema utseende',
    keywordsEn: 'account password 2fa two-factor passkey language english norwegian dark mode theme',
  },
];

function scoreField(text: string, needle: string, tokens: readonly string[]): number {
  const words = text.split(/[\s\-/(),.:]+/).filter(Boolean);
  if (text === needle) return 600;
  if (text.startsWith(needle)) return 500;
  if (words.some((w) => w.startsWith(needle))) return 420;
  if (tokens.length > 1 && tokens.every((tok) => words.some((w) => w.startsWith(tok)))) {
    return 380;
  }
  if (text.includes(needle)) return 300;
  if (tokens.length > 1 && tokens.every((tok) => text.includes(tok))) return 260;
  return 0;
}

/**
 * Filter and relevance-rank company settings items against a user query.
 * Matches across both Norwegian and English titles, subtitles, and keywords.
 */
export function filterOrgSettings(
  query: string,
  visibility: OrgSearchVisibility,
  items: readonly OrgSearchItem[] = ORG_SEARCH_ITEMS,
): OrgSearchMatch[] {
  const needle = normalise(query);
  if (needle === '') return [];
  const tokens = needle.split(/\s+/).filter(Boolean);
  const en = isEnglish();

  const scored: Array<{ match: OrgSearchMatch; score: number; index: number }> = [];

  items.forEach((item, index) => {
    if (visibility.isTestCompany === true && item.tab === 'tilkoblinger') return;
    if (item.isVisible && !item.isVisible(visibility)) return;

    const titleNb = normalise(item.titleNb);
    const titleEn = normalise(item.titleEn);
    const subNb = normalise(item.subtitleNb);
    const subEn = normalise(item.subtitleEn);
    const kwNb = normalise(item.keywordsNb);
    const kwEn = normalise(item.keywordsEn);
    const tabNb = item.tab !== null ? normalise(ORG_TAB_LABELS[item.tab].nb) : '';
    const tabEn = item.tab !== null ? normalise(ORG_TAB_LABELS[item.tab].en) : '';

    const haystack = `${titleNb} ${titleEn} ${subNb} ${subEn} ${kwNb} ${kwEn} ${tabNb} ${tabEn}`;
    if (!tokens.every((tok) => haystack.includes(tok))) return;

    const titleScore = Math.max(
      scoreField(titleNb, needle, tokens),
      scoreField(titleEn, needle, tokens),
    );
    const kwScore = Math.max(scoreField(kwNb, needle, tokens), scoreField(kwEn, needle, tokens));
    const subScore = Math.max(scoreField(subNb, needle, tokens), scoreField(subEn, needle, tokens));
    // Prefer on-page settings slightly above external shortcuts on ties.
    const onPageBonus = item.tab !== null ? 25 : 0;
    const score =
      (titleScore > 0 ? titleScore + 200 : kwScore > 0 ? kwScore + 80 : Math.max(subScore, 50)) +
      onPageBonus;

    const badge =
      item.tab !== null
        ? en
          ? ORG_TAB_LABELS[item.tab].en
          : ORG_TAB_LABELS[item.tab].nb
        : en
          ? 'Other page →'
          : 'Annen side →';

    scored.push({
      score,
      index,
      match: {
        item,
        title: en ? item.titleEn : item.titleNb,
        subtitle: en ? item.subtitleEn : item.subtitleNb,
        badge,
        isExternal: item.tab === null,
      },
    });
  });

  scored.sort((a, b) => b.score - a.score || a.index - b.index);
  return scored.map((entry) => entry.match);
}
