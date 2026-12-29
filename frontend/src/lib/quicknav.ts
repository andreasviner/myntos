/**
 * Structured module directory and instant search filter for the signed-in
 * «Mer» / "More" navigation launcher and the global Cmd/Ctrl+K quick-jump palette.
 *
 * Pure data + filter helpers live here so they stay unit-tested with Vitest
 * and shared between BaseLayout's template and the client-side controller.
 */

import { normaliseSearchText as normaliseQuery } from './format';
import { isEnglish } from './i18n';

export type NavSpecialtyRule =
  | 'always'
  | 'as_only'
  | 'group'
  | 'bureau'
  | 'association'
  | 'non_vat';

export interface NavCompanyContext {
  orgForm?: string | null;
  vatRegistered?: boolean;
  companyCount?: number;
  favoritePaths?: ReadonlySet<string>;
  currentPathname?: string;
}

export const MAX_FAVORITE_NAV_PATHS = 12;

export interface NavModuleItem {
  href: string;
  label: string;
  group: string;
  keywords: string;
  enLabel?: string;
  enGroup?: string;
  enKeywords?: string;
  /** True when the page requires the optional in-process KI plugin (`features.ki`). */
  kiOnly?: boolean;
  /**
   * Auto-compacts rarely used or company-form-specific modules into the
   * collapsed «Flere spesialverktøy» section inside «Mer» unless relevant to
   * the active company, starred as a favorite, active right now, or searched.
   */
  specialty?: NavSpecialtyRule;
}

export interface NavModuleGroup {
  id: string;
  label: string;
  enLabel?: string;
  icon: string;
  items: readonly NavModuleItem[];
}

export function displayNavLabel(item: NavModuleItem): string {
  return isEnglish() && item.enLabel ? item.enLabel : item.label;
}

export function displayNavGroup(item: NavModuleItem): string {
  return isEnglish() && item.enGroup ? item.enGroup : item.group;
}

export const APP_MODULE_GROUPS: readonly NavModuleGroup[] = [
  {
    id: 'bank',
    label: 'Bank og betaling',
    enLabel: 'Bank and payments',
    icon: 'M3 7h18v11H3V7Zm0 4h18M7 15h3',
    items: [
      {
        href: '/bank/',
        label: 'Bankavstemming',
        enLabel: 'Bank reconciliation',
        group: 'Bank og betaling',
        enGroup: 'Bank and payments',
        keywords: 'camt kontoutskrift avstemme',
        enKeywords: 'bank statement reconciliation camt053 match',
      },
      {
        href: '/betalinger/',
        label: 'Betalinger og remittering',
        enLabel: 'Payments and remittance',
        group: 'Bank og betaling',
        enGroup: 'Bank and payments',
        keywords: 'remittering pain001 ocr camt054 kid bankkobling psd2',
        enKeywords: 'payments remittance payout pain001 ocr camt054 kid bank connection psd2',
      },
      {
        href: '/organisasjon/#bankintegrasjon',
        label: 'Bankintegrasjon',
        enLabel: 'Bank integration',
        group: 'Bank og betaling',
        enGroup: 'Bank and payments',
        keywords: 'psd2 open banking bankintegrasjon bankkobling sanntidssaldo bankid automatisk synk',
        enKeywords: 'psd2 open banking bank integration live balance bankid automatic sync',
      },
      {
        href: '/firmakort/',
        label: 'Firmakort',
        enLabel: 'Company cards',
        group: 'Bank og betaling',
        enGroup: 'Bank and payments',
        keywords: 'kredittkort eurocard pleo mynt kvittering 2385',
        enKeywords: 'credit card corporate card receipts 2385',
        specialty: 'always',
      },
      {
        href: '/leverandorfaktura/',
        label: 'Leverandørfakturaer',
        enLabel: 'Supplier invoices',
        group: 'Bank og betaling',
        enGroup: 'Bank and payments',
        keywords: '2400 regninger gjeld valuta valutavurdering',
        enKeywords: 'vendor bills accounts payable ap currency revaluation 2400',
      },
      {
        href: '/autopost/',
        label: 'Automatisk bokføring',
        enLabel: 'Automatic bookkeeping',
        group: 'Bank og betaling',
        enGroup: 'Bank and payments',
        keywords: 'autopost ki regler ehf leverandørregel',
        enKeywords: 'autopost ai rules ehf supplier rules automation',
        specialty: 'always',
      },
      {
        href: '/attestering/',
        label: 'Attestering',
        enLabel: 'Invoice approval',
        group: 'Bank og betaling',
        enGroup: 'Bank and payments',
        keywords: 'godkjenn betaling',
        enKeywords: 'approve payment bills workflow',
        specialty: 'always',
      },
      {
        href: '/oppgjor/',
        label: 'Oppgjør og Z-rapport',
        enLabel: 'Settlements and Z-report',
        group: 'Bank og betaling',
        enGroup: 'Bank and payments',
        keywords: 'vipps stripe klarna zettle sumup shopify kasse',
        enKeywords: 'settlement pos cash register z-report vipps stripe klarna shopify',
        specialty: 'always',
      },
    ],
  },
  {
    id: 'salg',
    label: 'Salg, lager og timer',
    enLabel: 'Sales, inventory and time',
    icon: 'M6 3h9l4 4v14H6V3Zm8 1v4h4M9 12h6M9 16h4',
    items: [
      {
        href: '/tilbud/',
        label: 'Tilbud og ordre',
        enLabel: 'Quotes and orders',
        group: 'Salg, lager og timer',
        enGroup: 'Sales, inventory and time',
        keywords: 'salg pristilbud',
        enKeywords: 'quotes estimates sales orders proposals',
      },
      {
        href: '/massefakturering/',
        label: 'Utsendelse og purreplan',
        enLabel: 'Batch invoicing and reminders',
        group: 'Salg, lager og timer',
        enGroup: 'Sales, inventory and time',
        keywords: 'kundegrupper massefakturering purreplan inkasso delingslenke pakkseddel epost',
        enKeywords: 'customer groups bulk invoicing dunning reminders debt collection packing slip',
        specialty: 'always',
      },
      {
        href: '/crm/',
        label: 'CRM og salgspipeline',
        enLabel: 'CRM and sales pipeline',
        group: 'Salg, lager og timer',
        enGroup: 'Sales, inventory and time',
        keywords: 'salg muligheter kontakter oppfølging pipeline',
        enKeywords: 'crm deals leads opportunities contacts follow-up pipeline',
        specialty: 'always',
      },
      {
        href: '/parter/',
        label: 'Kunder og leverandører',
        enLabel: 'Customers and suppliers',
        group: 'Salg, lager og timer',
        enGroup: 'Sales, inventory and time',
        keywords: 'motparter kontakter reskontro',
        enKeywords: 'customers suppliers vendors counterparties contacts subledger',
      },
      {
        href: '/produkter/',
        label: 'Produktregister',
        enLabel: 'Product catalogue',
        group: 'Salg, lager og timer',
        enGroup: 'Sales, inventory and time',
        keywords: 'varer tjenester priser',
        enKeywords: 'products goods services items prices',
      },
      {
        href: '/lager/',
        label: 'Lager og innkjøp',
        enLabel: 'Inventory and purchasing',
        group: 'Salg, lager og timer',
        enGroup: 'Sales, inventory and time',
        keywords: 'varelager innkjøpsordre fifo varetelling plukkliste po',
        enKeywords: 'inventory warehouse stock purchase orders fifo stocktake picking list',
        specialty: 'always',
      },
      {
        href: '/timer/',
        label: 'Timer og prosjekter',
        enLabel: 'Time tracking and projects',
        group: 'Salg, lager og timer',
        enGroup: 'Sales, inventory and time',
        keywords: 'timeregistrering fakturerbare prosjektregnskap lønnsomhet wip fastpris akonto',
        enKeywords: 'time tracking billable hours project accounting profitability wip fixed price',
      },
      {
        href: '/reise/',
        label: 'Reise og kjørebok',
        enLabel: 'Travel and mileage',
        group: 'Salg, lager og timer',
        enGroup: 'Sales, inventory and time',
        keywords: 'utlegg diett utland autopass km',
        enKeywords: 'travel expenses per diem allowance mileage logbook reimbursement',
      },
    ],
  },
  {
    id: 'regnskap',
    label: 'Regnskap og kontroll',
    enLabel: 'Accounting and audit',
    icon: 'M5 4h14v16l-3-2-4 2-4-2-3 2V4Zm3 5h8M8 13h5',
    items: [
      {
        href: '/bilag/',
        label: 'Bilag',
        enLabel: 'Vouchers',
        group: 'Regnskap og kontroll',
        enGroup: 'Accounting and audit',
        keywords: 'bilagsarkiv hovedbok posteringer',
        enKeywords: 'vouchers archive receipts journal entries general ledger',
      },
      {
        href: '/dokumentarkiv/',
        label: 'Dokumentarkiv',
        enLabel: 'Document archive',
        group: 'Regnskap og kontroll',
        enGroup: 'Accounting and audit',
        keywords: 'dokumenter arkiv låneavtale kontrakt avtale leieavtale vedlegg papirer',
        enKeywords: 'documents archive loan agreement contract lease attachment papers',
      },
      {
        href: '/regnskap/',
        label: 'Regnskapet år for år',
        enLabel: 'Financial reports',
        group: 'Regnskap og kontroll',
        enGroup: 'Accounting and audit',
        keywords: 'resultat balanse saldobalanse hovedbok rapporter excel csv eksport',
        enKeywords: 'income statement profit loss balance sheet trial balance general ledger reports excel csv',
      },
      {
        href: '/manuelt-bilag/',
        label: 'Manuelt bilag',
        enLabel: 'Manual journal entry',
        group: 'Regnskap og kontroll',
        enGroup: 'Accounting and audit',
        keywords: 'debet kredit fri postering',
        enKeywords: 'manual journal entry debit credit double entry',
      },
      {
        href: '/avstemming/',
        label: 'Avstemming',
        enLabel: 'Account reconciliation',
        group: 'Regnskap og kontroll',
        enGroup: 'Accounting and audit',
        keywords: 'kontroll sjekkliste balanse',
        enKeywords: 'reconciliation checklist balance control review',
        specialty: 'always',
      },
      {
        href: '/periodisering/',
        label: 'Periodisering',
        enLabel: 'Accruals and deferrals',
        group: 'Regnskap og kontroll',
        enGroup: 'Accounting and audit',
        keywords: 'forskudd fordeling avsetning',
        enKeywords: 'accruals deferrals prepayments allocation',
        specialty: 'always',
      },
      {
        href: '/anlegg/',
        label: 'Anlegg og avskrivning',
        enLabel: 'Fixed assets and depreciation',
        group: 'Regnskap og kontroll',
        enGroup: 'Accounting and audit',
        keywords: 'driftsmidler saldogruppe',
        enKeywords: 'fixed assets depreciation declining balance register',
        specialty: 'always',
      },
      {
        href: '/kontoplan/',
        label: 'Kontoplan',
        enLabel: 'Chart of accounts',
        group: 'Regnskap og kontroll',
        enGroup: 'Accounting and audit',
        keywords: 'ns4102 kontoer',
        enKeywords: 'chart of accounts ns4102 ledger accounts',
      },
      {
        href: '/avdelinger/',
        label: 'Avdelinger',
        enLabel: 'Departments',
        group: 'Regnskap og kontroll',
        enGroup: 'Accounting and audit',
        keywords: 'prosjekt driftsgren dimensjon',
        enKeywords: 'departments cost centers dimensions',
      },
      {
        href: '/perioder/',
        label: 'Periodelås og hendelseslogg',
        enLabel: 'Period lock and audit log',
        group: 'Regnskap og kontroll',
        enGroup: 'Accounting and audit',
        keywords: 'lås logg revisjonsspor',
        enKeywords: 'period lock audit trail event log close month',
        specialty: 'always',
      },
      {
        href: '/byraa/',
        label: 'Byråkontroll og AML',
        enLabel: 'Practice controls and AML',
        group: 'Regnskap og kontroll',
        enGroup: 'Accounting and audit',
        keywords: 'regnskapsfører byrå hvitvasking aml kyc oppdragsavtale grfs sjekkliste kommentar 2fa',
        enKeywords: 'accountant practice firm aml kyc anti-money laundering engagement letter grfs checklist',
        specialty: 'bureau',
      },
    ],
  },
  {
    id: 'innlevering',
    label: 'Mva, skatt og år',
    enLabel: 'VAT, tax and year-end',
    icon: 'M4 20h16M6 20V10m4 10V10m4 10V10m4 10V10M3 10l9-6 9 6',
    items: [
      {
        href: '/mva/',
        label: 'Mva-melding',
        enLabel: 'VAT return',
        group: 'Mva, skatt og år',
        enGroup: 'VAT, tax and year-end',
        keywords: 'merverdiavgift termin skatteetaten',
        enKeywords: 'vat return tax filing mva altinn skatteetaten',
      },
      {
        href: '/mva-registrering/',
        label: 'Mva-registrering',
        enLabel: 'VAT registration',
        group: 'Mva, skatt og år',
        enGroup: 'VAT, tax and year-end',
        keywords: 'mva registrering 50000 50 000 grense etterfakturering tilbakegående avgiftsoppgjør mål',
        enKeywords: 'vat registration 50000 threshold goal supplemental invoicing retroactive deduction',
        specialty: 'non_vat',
      },
      {
        href: '/toll-og-mva/',
        label: 'Toll, spesial-mva og fiskeri',
        enLabel: 'Customs, special VAT and fisheries',
        group: 'Mva, skatt og år',
        enGroup: 'VAT, tax and year-end',
        keywords: 'tolldeklarasjon forholdsmessig mva kompensasjon oss voec fiskeri mengde import csv',
        enKeywords: 'customs declaration import vat proportional compensation oss voec fisheries',
        specialty: 'always',
      },
      {
        href: '/frister/',
        label: 'Frister',
        enLabel: 'Deadlines',
        group: 'Mva, skatt og år',
        enGroup: 'VAT, tax and year-end',
        keywords: 'kalender forfall innlevering forskuddsskatt',
        enKeywords: 'deadlines calendar due dates filing advance tax',
      },
      {
        href: '/meldinger/',
        label: 'Meldinger og krav',
        enLabel: 'Notices and tax claims',
        group: 'Mva, skatt og år',
        enGroup: 'VAT, tax and year-end',
        keywords: 'altinn dialogporten skatt forskuddsskatt skatteoppgjør',
        enKeywords: 'altinn inbox messages tax claims assessment advance tax',
        specialty: 'always',
      },
      {
        href: '/skattemelding/',
        label: 'Skattemelding',
        enLabel: 'Tax return',
        group: 'Mva, skatt og år',
        enGroup: 'VAT, tax and year-end',
        keywords: 'næringsspesifikasjon as enk skatteoppgjør forskuddsskatt jordbrukskonto',
        enKeywords: 'tax return corporate tax sole proprietorship business specification altinn',
      },
      {
        href: '/aksjonaer/',
        label: 'Aksjonærregisteroppgave',
        enLabel: 'Shareholder register return',
        group: 'Mva, skatt og år',
        enGroup: 'VAT, tax and year-end',
        keywords: 'rf-1086 aksjeeierbok aksjer',
        enKeywords: 'shareholder register rf-1086 cap table shares equity',
        specialty: 'as_only',
      },
      {
        href: '/aarsregnskap/',
        label: 'Årsregnskap',
        enLabel: 'Annual accounts',
        group: 'Mva, skatt og år',
        enGroup: 'VAT, tax and year-end',
        keywords: 'rr-0002 regnskapsregisteret noter',
        enKeywords: 'annual accounts financial statements rr-0002 notes brreg',
        specialty: 'as_only',
      },
      {
        href: '/arsavslutning/',
        label: 'Årsavslutning',
        enLabel: 'Year-end closing',
        group: 'Mva, skatt og år',
        enGroup: 'VAT, tax and year-end',
        keywords: 'avslutt år disponering skatt',
        enKeywords: 'year-end closing close fiscal year profit allocation',
      },
      {
        href: '/inngaende-balanse/',
        label: 'Inngående balanse',
        enLabel: 'Opening balance',
        group: 'Mva, skatt og år',
        enGroup: 'VAT, tax and year-end',
        keywords: 'ib oppstart saldo',
        enKeywords: 'opening balance starting balances migration',
      },
      {
        href: '/saft/',
        label: 'SAF-T',
        enLabel: 'SAF-T export',
        group: 'Mva, skatt og år',
        enGroup: 'VAT, tax and year-end',
        keywords: 'eksport bokettersyn zip backup sikkerhetskopi excel',
        enKeywords: 'saf-t export audit backup zip excel archive',
      },
    ],
  },
  {
    id: 'lonn',
    label: 'Lønn, HR og plan',
    enLabel: 'Payroll, HR and planning',
    icon: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2m11-12a4 4 0 1 1-8 0 4 4 0 0 1 8 0Zm7 12v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75',
    items: [
      {
        href: '/lonn/',
        label: 'Lønn',
        enLabel: 'Payroll',
        group: 'Lønn, HR og plan',
        enGroup: 'Payroll, HR and planning',
        keywords: 'lønnskjøring lønnsslipp skattekort feriepenger naturalytelser utleggstrekk lønnsarter',
        enKeywords: 'payroll salary payslip tax card holiday pay benefits deductions employees',
      },
      {
        href: '/amelding/',
        label: 'A-melding',
        enLabel: 'A-melding',
        group: 'Lønn, HR og plan',
        enGroup: 'Payroll, HR and planning',
        keywords: 'a02 a07 arbeidsgiveravgift',
        enKeywords: 'a-melding payroll filing employer nic a02 a07 skatteetaten',
      },
      {
        href: '/vaktplan/',
        label: 'Vaktplan og kapasitet',
        enLabel: 'Shifts and capacity',
        group: 'Lønn, HR og plan',
        enGroup: 'Payroll, HR and planning',
        keywords: 'vakt skift turnus bytte ressursplan kapasitet',
        enKeywords: 'shifts roster schedule swap capacity planning',
        specialty: 'always',
      },
      {
        href: '/fravaer/',
        label: 'Ferie og fravær',
        enLabel: 'Holiday and leave',
        group: 'Lønn, HR og plan',
        enGroup: 'Payroll, HR and planning',
        keywords: 'feriesaldo sykemelding egenmelding permisjon inntektsmelding nav',
        enKeywords: 'vacation holiday balance sick leave absence parental nav income report',
        specialty: 'always',
      },
      {
        href: '/hr/',
        label: 'HR og personal',
        enLabel: 'HR and personnel',
        group: 'Lønn, HR og plan',
        enGroup: 'Payroll, HR and planning',
        keywords: 'personalmappe arbeidsavtale onboarding offboarding sertifikat utstyr',
        enKeywords: 'hr personnel files employment contracts onboarding offboarding certificates equipment',
        specialty: 'always',
      },
      {
        href: '/budsjett/',
        label: 'Budsjett',
        enLabel: 'Budget',
        group: 'Lønn, HR og plan',
        enGroup: 'Payroll, HR and planning',
        keywords: 'plan prognose avvik scenario balanse likviditet dimensjon',
        enKeywords: 'budget forecast variance scenario financial plan',
      },
      {
        href: '/likviditet/',
        label: 'Likviditetsprognose',
        enLabel: 'Cash flow forecast',
        group: 'Lønn, HR og plan',
        enGroup: 'Payroll, HR and planning',
        keywords: 'kontantstrøm 90 dager',
        enKeywords: 'cash flow liquidity forecast 90 days',
      },
      {
        href: '/laan/',
        label: 'Lån og utbytte',
        enLabel: 'Loans and dividends',
        group: 'Lønn, HR og plan',
        enGroup: 'Payroll, HR and planning',
        keywords: 'nedbetaling renter aksjeutbytte',
        enKeywords: 'loans repayments interest dividends',
        specialty: 'as_only',
      },
      {
        href: '/verdipapirer/',
        label: 'Verdipapirer og formue',
        enLabel: 'Securities and wealth',
        group: 'Lønn, HR og plan',
        enGroup: 'Payroll, HR and planning',
        keywords: 'aksjer fond eiendom',
        enKeywords: 'securities stocks funds real estate wealth tax',
        specialty: 'always',
      },
    ],
  },
  {
    id: 'bransje',
    label: 'Konsern, bransje og bytte',
    enLabel: 'Group, industry and migration',
    icon: 'M3 21h18M5 21V7l8-4v18m6 0V11l-6-4',
    items: [
      {
        href: '/konsern/',
        label: 'Konsern og avansert skatt',
        enLabel: 'Group and advanced tax',
        group: 'Konsern, bransje og bytte',
        enGroup: 'Group, industry and migration',
        keywords: 'konsolidering eliminering mellombalanse rf1321 konsernbidrag deltakeroppgave',
        enKeywords: 'group consolidation eliminations interim balance group contribution partnership',
        specialty: 'group',
      },
      {
        href: '/avtaler/',
        label: 'Avtaler, utleie og HMS',
        enLabel: 'Contracts, leases and HSE',
        group: 'Konsern, bransje og bytte',
        enGroup: 'Group, industry and migration',
        keywords: 'kontrakt leieavtale kpi sjekkliste hms',
        enKeywords: 'contracts leases cpi indexation checklists hse',
        specialty: 'always',
      },
      {
        href: '/forening/',
        label: 'Forening og stiftelse',
        enLabel: 'Associations and nonprofits',
        group: 'Konsern, bransje og bytte',
        enGroup: 'Group, industry and migration',
        keywords: 'medlemmer kontingent gaver gaveinnberetning momskompensasjon',
        enKeywords: 'association foundation nonprofit members dues donations vat compensation',
        specialty: 'association',
      },
      {
        href: '/klimaregnskap/',
        label: 'Klimaregnskap (ESG)',
        enLabel: 'Carbon accounting (ESG)',
        group: 'Konsern, bransje og bytte',
        enGroup: 'Group, industry and migration',
        keywords: 'co2 utslipp scope esg bærekraft',
        enKeywords: 'carbon accounting emissions scope esg sustainability climate',
        specialty: 'always',
      },
      {
        href: '/avvikling/',
        label: 'Avvikling og SAF-T-årsoppgjør',
        enLabel: 'Liquidation and SAF-T year-end',
        group: 'Konsern, bransje og bytte',
        enGroup: 'Group, industry and migration',
        keywords: 'oppløsning avvikling as protokoll selvstendig årsoppgjør',
        enKeywords: 'liquidation dissolution wind up company minutes standalone year-end',
        specialty: 'always',
      },
      {
        href: '/tidligere-program/',
        label: 'Hent fra annet program',
        enLabel: 'Import from another program',
        group: 'Konsern, bransje og bytte',
        enGroup: 'Group, industry and migration',
        keywords: 'import fiken tripletex saf-t',
        enKeywords: 'import migration fiken tripletex poweroffice saf-t',
      },
    ],
  },
];

export const PRIMARY_NAV_QUICK_ITEMS: readonly NavModuleItem[] = [
  { href: '/', label: 'Oversikt', enLabel: 'Overview', group: 'Hovedsider', enGroup: 'Main pages', keywords: 'forside dashboard start', enKeywords: 'home overview dashboard start' },
  { href: '/kontantstrom/', label: 'Bokfør', enLabel: 'Post', group: 'Hovedsider', enGroup: 'Main pages', keywords: 'bokføre betaling kontantstrøm føre kvittering inn ut', enKeywords: 'post book cashflow payments record receipt income expense' },
  { href: '/faktura/', label: 'Faktura', enLabel: 'Invoices', group: 'Hovedsider', enGroup: 'Main pages', keywords: 'salgsdokument ehf peppol kreditnota tap på krav', enKeywords: 'invoice sales ehf peppol credit note bad debt' },
  { href: '/innkommende/', label: 'Innboks', enLabel: 'Inbox', group: 'Hovedsider', enGroup: 'Main pages', keywords: 'innboks mottatt leverandør ehf bilag', enKeywords: 'inbox incoming received supplier ehf bills' },
  { href: '/analyse/', label: 'Analyse', enLabel: 'Analytics', group: 'Hovedsider', enGroup: 'Main pages', keywords: 'ki-revisor grafer tall', enKeywords: 'analytics charts audit insights ai', kiOnly: true },
  { href: '/ki/', label: 'KI', enLabel: 'AI', group: 'Hovedsider', enGroup: 'Main pages', keywords: 'chat assistent spør regnskapet', enKeywords: 'ai chat assistant ask books', kiOnly: true },
  { href: '/godkjenning/', label: 'Godkjenning', enLabel: 'Approvals', group: 'Hovedsider', enGroup: 'Main pages', keywords: 'ki-agent api nøkkel forespørsel ventende godkjenn', enKeywords: 'approvals ai agent api key pending' },
  { href: '/mva-justeringer/', label: 'Uttak og justering (mva)', enLabel: 'VAT adjustments', group: 'Mva, skatt og år', enGroup: 'VAT, tax and year-end', keywords: 'mva merverdiavgift justering tilbakeføring tap på krav kapitalvare', enKeywords: 'vat adjustments reversal bad debt capital goods' },
  { href: '/buskap/', label: 'Buskap og lager (landbruk)', enLabel: 'Livestock and farm inventory', group: 'Mva, skatt og år', enGroup: 'VAT, tax and year-end', keywords: 'dyr fôr korn landbruk gård takseringsregler jordbrukskonto', enKeywords: 'livestock agriculture farm grain feed valuation' },
  { href: '/private-uttak/', label: 'Private uttak (landbruk)', enLabel: 'Private farm withdrawals', group: 'Mva, skatt og år', enGroup: 'VAT, tax and year-end', keywords: 'landbruk gård husholdning melk kjøtt ved mva uttak', enKeywords: 'private withdrawals agriculture farm household' },
  { href: '/nytt-selskap/', label: 'Legg til selskap', enLabel: 'Add company', group: 'Oppsett', enGroup: 'Setup', keywords: 'nytt selskap opprett regnskap brreg orgnr', enKeywords: 'new company create add brreg org number' },
  { href: '/organisasjon/#oppsett', label: 'Oppsett for selskapet', enLabel: 'Company setup', group: 'Oppsett', enGroup: 'Setup', keywords: 'sjekkliste kom i gang bankkonto efaktura altinn bankintegrasjon psd2', enKeywords: 'setup checklist onboarding bank account e-invoice altinn bank integration psd2' },
  { href: '/organisasjon/#selskap', label: 'Innstillinger for selskapet', enLabel: 'Company settings', group: 'Oppsett', enGroup: 'Setup', keywords: 'bankkonto mva medlemmer roller enhetsregisteret styre datadeling', enKeywords: 'company settings bank account vat members roles enhetsregisteret board data sharing' },
  { href: '/organisasjon/#tilpasning', label: 'Tilpasning (logo, faktura, KID)', enLabel: 'Customisation (logo, invoice, KID)', group: 'Oppsett', enGroup: 'Setup', keywords: 'tilpasning logo firmalogo faktura utseende pdf stil nummerserie fakturanummer kid ocr purreplan landbruk ki', enKeywords: 'customisation customization logo invoice pdf style numbering series kid ocr reminder schedule farming ai' },
  { href: '/organisasjon/#tilkoblinger', label: 'Tilkoblinger (Altinn, E-faktura, bank)', enLabel: 'Connections (Altinn, e-invoicing, bank)', group: 'Oppsett', enGroup: 'Setup', keywords: 'tilkoblinger altinn systembruker efaktura peppol ehf bankintegrasjon psd2 e-post outlook imap', enKeywords: 'connections altinn system user e-invoice peppol ehf bank integration psd2 email outlook imap' },
  { href: '/utvikler/', label: 'Utviklerinnstillinger', enLabel: 'Developer settings', group: 'Oppsett', enGroup: 'Setup', keywords: 'api nøkkel ki-backend oauth mcp sandkasse', enKeywords: 'developer settings api key ai backend oauth mcp sandbox' },
  { href: '/webhooks/', label: 'Utgående webhooks', enLabel: 'Outgoing webhooks', group: 'Oppsett', enGroup: 'Setup', keywords: 'hendelser integrasjon', enKeywords: 'webhooks events integration' },
  { href: '/klienter/', label: 'Klientoversikt', enLabel: 'Client overview', group: 'Oppsett', enGroup: 'Setup', keywords: 'regnskapsfører selskaper', enKeywords: 'clients accountant companies overview' },
  { href: '/kontohjelp/', label: 'Kontohjelp og ordbok', enLabel: 'Account guide and glossary', group: 'Hjelp', enGroup: 'Help', keywords: 'hvilken konto ordbok hjelp', enKeywords: 'account guide glossary dictionary help' },
  { href: '/?forside=1', label: 'Offentlig forside', enLabel: 'Public front page', group: 'Hjelp', enGroup: 'Help', keywords: 'offentlig forside myntos.no informasjon landingsside om myntos hjem', enKeywords: 'public front page home landing marketing info about myntos' },
  { href: '/funksjoner/', label: 'Funksjoner', enLabel: 'Features', group: 'Hjelp', enGroup: 'Help', keywords: 'funksjoner offentlig hva kan myntos', enKeywords: 'features capabilities public' },
  { href: '/priser/', label: 'Priser', enLabel: 'Pricing', group: 'Hjelp', enGroup: 'Help', keywords: 'priser gratis kostnad abonnement 0 kr', enKeywords: 'pricing free cost subscription' },
  { href: '/tilbakemelding/', label: 'Gi tilbakemelding', enLabel: 'Send feedback', group: 'Hjelp', enGroup: 'Help', keywords: 'tilbakemelding feedback feil bug forbedring ønske forslag melde si fra', enKeywords: 'feedback bug report suggestion feature request' },
  { href: '/planer/', label: 'KI-planer', enLabel: 'AI plans', group: 'Oppsett', enGroup: 'Setup', keywords: 'kvote plan abonnement ultra pro ekspert pris', enKeywords: 'ai plans quota subscription ultra pro expert pricing', kiOnly: true },
  { href: '/ki/about/', label: 'Om KI i Myntos', enLabel: 'About AI in Myntos', group: 'Oppsett', enGroup: 'Setup', keywords: 'ki modeller personvern eøs nivåer ultra', enKeywords: 'about ai models privacy eea tiers ultra', kiOnly: true },
  { href: '/konto/', label: 'Din konto', enLabel: 'Your account', group: 'Oppsett', enGroup: 'Setup', keywords: 'passord 2fa tofaktor passnøkkel enheter epost e-post mail navn profil', enKeywords: 'account password 2fa two-factor passkey devices language email mail name profile' },
];

export const ALL_QUICK_NAV_ITEMS: readonly NavModuleItem[] = [
  ...PRIMARY_NAV_QUICK_ITEMS,
  ...APP_MODULE_GROUPS.flatMap((group) => group.items),
];

function scoreLabel(label: string, needle: string, tokens: readonly string[]): number {
  const labelWords = label.split(/[\s\-/(),]+/).filter(Boolean);
  if (label === needle) return 600;
  if (label.startsWith(needle)) return 500;
  if (labelWords.some((word) => word.startsWith(needle))) return 400;
  if (
    tokens.length > 1 &&
    tokens.every((token) => labelWords.some((word) => word.startsWith(token)))
  ) {
    return 380;
  }
  if (label.includes(needle)) return 300;
  if (tokens.length > 1 && tokens.every((token) => label.includes(token))) return 280;
  return 0;
}

/**
 * Score a matched QuickNav item by relevance so direct label hits always float
 * to the top ahead of keyword or group matches (ties keep their original order).
 */
function scoreQuickNavMatch(
  item: NavModuleItem,
  needle: string,
  tokens: readonly string[],
): number {
  const nbLabel = item.label.toLowerCase().normalize('NFKC');
  const enLabel = (item.enLabel ?? '').toLowerCase().normalize('NFKC');
  const bestLabel = Math.max(
    scoreLabel(nbLabel, needle, tokens),
    enLabel ? scoreLabel(enLabel, needle, tokens) : 0,
  );
  if (bestLabel > 0) return bestLabel;

  const href = item.href.toLowerCase();
  if (href.includes(needle)) return 200;
  if (tokens.length > 1 && tokens.every((token) => href.includes(token))) return 180;
  return 100;
}

/**
 * Case-insensitive relevance-ranked match against label, group, path, and
 * Norwegian + English keywords. Preserves original order when scores tie.
 */
export function filterQuickNav(
  items: readonly NavModuleItem[],
  query: string,
): NavModuleItem[] {
  const needle = normaliseQuery(query);
  if (needle === '') return [...items];
  const tokens = needle.split(/\s+/).filter(Boolean);
  const scored: Array<{ item: NavModuleItem; score: number; index: number }> = [];
  items.forEach((item, index) => {
    const haystack = `${item.label} ${item.enLabel ?? ''} ${item.group} ${item.enGroup ?? ''} ${item.keywords} ${item.enKeywords ?? ''} ${item.href}`
      .toLowerCase()
      .normalize('NFKC');
    if (tokens.every((token) => haystack.includes(token))) {
      scored.push({ item, score: scoreQuickNavMatch(item, needle, tokens), index });
    }
  });
  scored.sort((a, b) => b.score - a.score || a.index - b.index);
  return scored.map((entry) => entry.item);
}

/** Whether a top-level nav href represents the current pathname. */
export function isActiveNavPath(pathname: string, href: string): boolean {
  const cleanPath = pathname === '' ? '/' : pathname.endsWith('/') ? pathname : `${pathname}/`;
  const rawHref = href.split('#')[0] ?? '/';
  if (rawHref.includes('?')) return false;
  const cleanHref = rawHref === '' ? '/' : rawHref.endsWith('/') ? rawHref : `${rawHref}/`;
  if (cleanHref === '/') return cleanPath === '/';
  return cleanPath === cleanHref || cleanPath.startsWith(cleanHref);
}

const NAV_ITEMS_BY_HREF = new Map<string, NavModuleItem>(
  ALL_QUICK_NAV_ITEMS.map((item) => [item.href, item]),
);

/** Look up any registered navigation item by its exact allowlisted href. */
export function findNavItemByHref(href: string): NavModuleItem | undefined {
  return NAV_ITEMS_BY_HREF.get(href);
}

const AS_ORG_FORMS = new Set(['AS', 'ASA', 'NUF', 'SA']);
const ASSOCIATION_ORG_FORMS = new Set(['FLI', 'STI', 'ORGL']);

/**
 * Decide whether a «Mer» module should stay tucked in the collapsed
 * «Flere spesialverktøy» section for the current company and user.
 *
 * Starred favorites and the currently visited route are always promoted into
 * the main menu; company-form-specific modules promote automatically when they
 * match the active company.
 */
export function isSpecialtyCompacted(
  item: Pick<NavModuleItem, 'href' | 'specialty'>,
  ctx: NavCompanyContext = {},
): boolean {
  const rule = item.specialty;
  if (!rule) return false;
  if (ctx.favoritePaths?.has(item.href)) return false;
  if (ctx.currentPathname && isActiveNavPath(ctx.currentPathname, item.href)) return false;

  const orgForm = (ctx.orgForm ?? '').trim().toUpperCase();
  switch (rule) {
    case 'as_only':
      return !AS_ORG_FORMS.has(orgForm);
    case 'association':
      return !ASSOCIATION_ORG_FORMS.has(orgForm);
    case 'group':
      return (ctx.companyCount ?? 0) < 2;
    case 'bureau':
      return (ctx.companyCount ?? 0) < 3;
    case 'non_vat':
      return ctx.vatRegistered === true;
    case 'always':
    default:
      return true;
  }
}
