/**
 * Shared English translations for canonical Norwegian backend accounting labels:
 * - Cash-flow categories (base + agriculture add-on + derived Refund/Credit note prefixes)
 * - Special voucher type labels (invoice payments, supplier payments, manual vouchers, etc.)
 * - SAF-T journal descriptions and VAT tax codes (including formatted `<select>` labels)
 * - NS 4102 standard and agriculture chart-of-accounts descriptions
 * - Statutory deadline labels, notes, and VAT period/category names
 * - Cash-flow forecast categories, descriptions, and warnings
 * - Import format detection labels
 *
 * Kept separate from `common.ts` for readability and imported into `EN_COMMON`
 * so live NO <-> EN toggling translates backend-returned strings across every page
 * while Norwegian users download zero bytes of this file.
 */

import type { PatternRule, TranslationDict } from '../types';
import { NB_MONTH_FULL as NB_FULL_MONTHS } from './helpers';

const NB_NAERING_LABELS: Record<string, string> = {
  'Alminnelig næring': 'General business',
  'alminnelig næring': 'general business',
  'Primærnæring (jord, skog, fiske)': 'Primary industry (agriculture, forestry, fishing)',
  'primærnæring (jord, skog, fiske)': 'primary industry (agriculture, forestry, fishing)',
  Kompensasjon: 'VAT compensation',
  kompensasjon: 'VAT compensation',
  'Omvendt avgiftsplikt': 'Reverse charge',
  'omvendt avgiftsplikt': 'reverse charge',
  'E-handel (VOEC)': 'E-commerce (VOEC)',
  'e-handel (VOEC)': 'e-commerce (VOEC)',
};

function ownLookup(dict: Readonly<Record<string, string>>, key: string): string | undefined {
  return Object.hasOwn(dict, key) ? dict[key] : undefined;
}

function enMonth(raw: string): string {
  return ownLookup(NB_FULL_MONTHS, raw.trim().toLowerCase()) ?? raw;
}

function enMonthSpan(raw: string): string {
  return raw
    .split(/[-–]/)
    .map((m) => enMonth(m))
    .join('–');
}

function enKrNumber(raw: string): string {
  const cleaned = raw.trim().replace(/\u00a0/g, ' ');
  const m = /^([−-])?([\d ]+)(?:,(\d{2}))?$/.exec(cleaned);
  if (!m) return `NOK ${raw}`;
  const sign = m[1] ? '−' : '';
  const digits = m[2]!.replace(/ /g, '');
  const grouped = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return `${sign}NOK ${grouped}${m[3] !== undefined ? `.${m[3]}` : ''}`;
}

function enDmyDate(raw: string): string {
  const m = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(raw.trim());
  if (!m) return raw;
  const months = [
    'Jan',
    'Feb',
    'Mar',
    'Apr',
    'May',
    'Jun',
    'Jul',
    'Aug',
    'Sep',
    'Oct',
    'Nov',
    'Dec',
  ];
  const mon = months[Number(m[2]) - 1];
  if (!mon) return raw;
  return `${Number(m[1])} ${mon} ${m[3]}`;
}

function lowercaseInitialUnlessAcronym(text: string): string {
  if (text.length === 0) return text;
  if (/^(?:VAT|NAV|OTP|RMP|EHF|SAF-T|A-melding|Z-report|NOK|EUR|USD|ENK|AS)\b/.test(text)) {
    return text;
  }
  return text[0]!.toLowerCase() + text.slice(1);
}

/** Special system voucher labels (`backend/src/myntos/api/v1/cashflow/helpers.py`). */
export const SPECIAL_VOUCHER_LABELS_EN: TranslationDict = {
  'Sammensatt bilag': 'Composite voucher',
  'Bilag fra tidligere program': 'Voucher from previous program',
  'Manuelt bilag': 'Manual voucher',
  'Innbetaling på faktura': 'Invoice payment',
  'Betaling av leverandørfaktura': 'Supplier invoice payment',
  'Forskuddsbetaling til leverandør': 'Supplier prepayment',
  'Purregebyr og forsinkelsesrente': 'Reminder fee and default interest',
  'Tap på fordring': 'Bad-debt write-off',
  'Utbetaling av kreditnota': 'Credit note refund',
  'Omføring av innbetaling': 'Payment reallocation',
  'Dagsoppgjør (Z-rapport)': 'Daily cash Z-report',
  Betalingsoppgjør: 'Payment settlement',
  Valutavurdering: 'Currency revaluation',
  Skatteoppgjør: 'Tax assessment',
  Kontooverføring: 'Account transfer',
  Firmakortkjøp: 'Corporate card purchase',
  Firmakortoppgjør: 'Corporate card settlement',
  'Utbetaling av reiseregning og utlegg': 'Travel claim and expense payout',
  'Utbetaling av NAV-refusjon': 'NAV refund payout',
  Låneutbetaling: 'Loan drawdown',
  Låneutvidelse: 'Loan increase',
  'Terminbeløp på lån': 'Loan instalment',
  'Ekstraordinært avdrag på lån': 'Extra loan repayment',
  'Renter på lån': 'Loan interest',
  Utbytteutbetaling: 'Dividend payout',
  'Kjøp av verdipapir': 'Purchase of security',
  'Salg av verdipapir': 'Sale of security',
  'Utbytte fra verdipapir': 'Dividend from security',
  Fiskerioppgjør: 'Fisheries settlement',
  'Forholdsmessig mva-fradrag': 'Proportional VAT deduction',
  Tolldeklarasjon: 'Customs declaration',
  Lønnsutbetaling: 'Salary payout',
};

/** Base and agriculture cash-flow category labels (`backend/src/myntos/domain/ledger/cashflow/`). */
export const CASH_FLOW_LABELS_EN: TranslationDict = {
  // Base income
  'Salg med 25 % mva': 'Sales with 25% VAT',
  'Salg med 15 % mva': 'Sales with 15% VAT',
  'Salg med 12 % mva': 'Sales with 12% VAT',
  'Salg uten mva': 'Sales without VAT',
  'Salg unntatt mva (utenfor mva-loven)': 'VAT-exempt sales (outside VAT Act)',
  'Salg til utlandet (utførsel)': 'Export sales (abroad)',
  'Salg av driftsmiddel': 'Sale of fixed asset',
  'Annen inntekt': 'Other income',
  Renteinntekt: 'Interest income',
  Valutagevinst: 'Foreign exchange gain',
  'Utbetaling av mva-melding fra Skatteetaten': 'VAT return refund from Skatteetaten',
  'Kundefordring (innbetaling, konto 1500)': 'Accounts receivable (incoming payment, account 1500)',
  'Nytt lån': 'New loan',
  'Innskudd fra eier': 'Owner capital contribution',

  // Base expenses
  Varekjøp: 'Purchases of goods',
  'Mva betalt ved innførsel (tollpass)': 'Import VAT paid at customs',
  'Regnskap, revisjon og juridisk bistand': 'Accounting, audit, and legal services',
  'Lønn til ansatte': 'Employee salaries',
  Arbeidsgiveravgift: "Employer's NIC (AGA)",
  'Leie av lokaler': 'Office and premises rent',
  'Strøm og oppvarming': 'Electricity and heating',
  'Verktøy og inventar': 'Tools and equipment',
  'Større anskaffelse (driftsmiddel)': 'Capital asset purchase (fixed asset)',
  Kontorrekvisita: 'Office supplies',
  'Programvare og datakostnad': 'Software and IT expenses',
  'Telefon og internett': 'Phone and internet',
  'Drivstoff og bilkostnad': 'Fuel and vehicle expenses',
  'Reise og opphold': 'Travel and accommodation',
  'Reklame og markedsføring': 'Advertising and marketing',
  Forsikring: 'Insurance',
  'Bank- og kortgebyr': 'Bank and card fees',
  'Renter og lånekostnad': 'Interest and financing costs',
  Valutatap: 'Foreign exchange loss',
  'Avdrag på lån': 'Loan principal repayment',
  'Betaling av kredittkort': 'Credit card bill payment',
  'Leverandørgjeld (betaling, konto 2400)': 'Accounts payable (payment, account 2400)',
  'Oppgjør av mva-melding til Skatteetaten': 'VAT return payment to Skatteetaten',
  'Utbetalt skyldig nettolønn': 'Net salary liability payment',
  'Innbetalt forskuddstrekk': 'Withholding tax payment',
  'Innbetalt skyldig arbeidsgiveravgift': "Employer's NIC (AGA) liability payment",
  Forskuddsskatt: 'Advance tax',
  'Betalt restskatt / betalbar skatt': 'Corporate income tax payment',
  'Annen driftskostnad': 'Other operating expense',
  'Uttak til eier': 'Owner withdrawal',

  // Agriculture add-on
  Melkeoppgjør: 'Milk settlement',
  'Distrikts- og grunntilskudd i melkeoppgjøret': 'District and base milk subsidy',
  Slakteoppgjør: 'Slaughterhouse settlement',
  'Distriktstilskudd i slakteoppgjøret': 'District slaughter subsidy',
  'Salg av livdyr': 'Sale of live animals',
  'Kornoppgjør og salg av frø': 'Grain settlement and seed sales',
  'Salg av høy, halm og grovfôr': 'Sale of hay, straw, and roughage',
  'Salg av poteter': 'Sale of potatoes',
  'Salg av grønnsaker, frukt og bær': 'Sale of vegetables, fruit, and berries',
  'Salg av egg og andre husdyrprodukter': 'Sale of eggs and other livestock products',
  'Salg av ull og skinn': 'Sale of wool and hides',
  'Leiekjøring og maskinarbeid for andre': 'Contract machinery work for others',
  'Tømmeroppgjør og salg av ved': 'Timber settlement and firewood sales',
  'Produksjonstilskudd: areal': 'Production subsidy: acreage',
  'Produksjonstilskudd: kulturlandskap': 'Production subsidy: cultural landscape',
  'Produksjonstilskudd: husdyr': 'Production subsidy: livestock',
  'Produksjonstilskudd: driftstilskudd': 'Production subsidy: operating grant',
  'Produksjonstilskudd: dyr på beite': 'Production subsidy: grazing livestock',
  Avløsertilskudd: 'Relief worker subsidy',
  'Miljøtilskudd (RMP, økologisk)': 'Environmental subsidy (RMP, organic)',
  'Annet tilskudd': 'Other subsidy',
  'Jordleie og beiteleie (utleie)': 'Land and pasture lease (income)',
  'Utleie av jakt og fiske': 'Hunting and fishing rights rental',
  'Utleie av melkekvote': 'Milk quota lease (income)',
  'Erstatning for avlingsskade eller tap av dyr': 'Crop damage or livestock loss compensation',
  'Utbetalt andelskapital fra samvirke': 'Cooperative share capital payout',
  'Utbetaling fra skogfond': 'Forestry fund disbursement',
  'Trekk: omsetningsavgift og forskningsavgift': 'Deduction: turnover and research levy',
  'Trekk: andelsinnskudd i samvirke': 'Deduction: cooperative share contribution',
  'Trekk til skogfond': 'Deduction to forestry fund',
  'Bunnfradrag eller avkorting i tilskudd': 'Subsidy threshold deduction or reduction',
  Kraftfôr: 'Concentrate feed',
  'Kjøp av grovfôr og halm': 'Purchase of roughage and straw',
  'Mineraler og tilskuddsfôr': 'Minerals and supplementary feed',
  'Gjødsel og kalk': 'Fertiliser and lime',
  'Såvarer og settepoteter': 'Seeds and seed potatoes',
  Plantevernmidler: 'Plant protection products',
  'Rundballeplast, strø og forbruksmateriell': 'Bale wrap, bedding, and consumables',
  'Ensileringsmidler og konservering': 'Silage additives and preservatives',
  Veterinær: 'Veterinarian',
  'Medisin til dyr': 'Veterinary medicine',
  'Inseminering og sædavgift': 'Insemination and breeding fees',
  Husdyrkontroll: 'Livestock recording service',
  'Kjøpt leiekjøring (pressing, tresking, jordarbeid)':
    'Hired contract work (baling, harvesting, tillage)',
  'Avløserlag og landbruksvikar': 'Relief ring and farm replacement worker',
  'Kjøp av dyr til buskapen': 'Purchase of livestock',
  'Jordleie og beiteleie (leie)': 'Land and pasture lease (expense)',
  'Leie av melkekvote': 'Milk quota lease (expense)',
};

const CASH_FLOW_LOOKUP_LOWER: Readonly<Record<string, string>> = Object.fromEntries(
  Object.entries(CASH_FLOW_LABELS_EN).map(([nb, en]) => [nb.toLowerCase(), en]),
);

/** Journal descriptions (`backend/src/myntos/domain/ledger/chart.py`). */
export const JOURNAL_DESCRIPTIONS_EN: TranslationDict = {
  'Inn- og utbetalinger': 'Incoming and outgoing payments',
  'Utgående fakturaer': 'Outgoing invoices',
  'Mva-oppgjør': 'VAT settlement',
  'Inngående balanse': 'Opening balance',
  'Bilag fra tidligere regnskapsprogram': 'Vouchers from previous accounting program',
  Årsavslutning: 'Year-end closing',
  'Telling av buskap og varelager ved årsslutt': 'Year-end livestock and inventory count',
  'Private uttak av egne produkter': 'Private withdrawals of own produce',
  'Manuelle bilag': 'Manual vouchers',
  Avskrivninger: 'Depreciation',
  Leverandørfakturaer: 'Supplier invoices',
  Periodisering: 'Accruals and deferrals',
  'Reiseregninger og kjørebok': 'Travel claims and mileage log',
  Lønnskjøringer: 'Payroll runs',
  'Lån og utbytte': 'Loans and dividends',
  'Betalings- og dagsoppgjør': 'Payment settlements and Z-reports',
  'Skatt og avstemming': 'Tax and reconciliation',
};

/** SAF-T VAT tax code descriptions (both with and without stated parenthetical rates). */
export const TAX_CODE_DESCRIPTIONS_EN: TranslationDict = {
  'Ingen merverdiavgiftsbehandling': 'No VAT treatment',
  'Inngående mva, høy sats (25 %)': 'Input VAT, standard rate (25%)',
  'Inngående mva, høy sats': 'Input VAT, standard rate',
  'Inngående mva, middels sats (15 %)': 'Input VAT, reduced food rate (15%)',
  'Inngående mva, middels sats': 'Input VAT, reduced food rate',
  'Inngående mva, kjøp av fisk og marine ressurser (11,11 %)':
    'Input VAT, purchase of fish and marine resources (11.11%)',
  'Inngående mva, kjøp av fisk og marine ressurser':
    'Input VAT, purchase of fish and marine resources',
  'Inngående mva, lav sats (12 %)': 'Input VAT, low rate (12%)',
  'Inngående mva, lav sats': 'Input VAT, low rate',
  'Mva betalt ved innførsel, høy sats (25 %)': 'Import VAT paid at customs, standard rate (25%)',
  'Mva betalt ved innførsel, høy sats': 'Import VAT paid at customs, standard rate',
  'Mva betalt ved innførsel, middels sats (15 %)': 'Import VAT paid at customs, reduced rate (15%)',
  'Mva betalt ved innførsel, middels sats': 'Import VAT paid at customs, reduced rate',
  'Utgående mva, høy sats (25 %)': 'Output VAT, standard rate (25%)',
  'Utgående mva, høy sats': 'Output VAT, standard rate',
  'Utgående mva, middels sats (15 %)': 'Output VAT, reduced food rate (15%)',
  'Utgående mva, middels sats': 'Output VAT, reduced food rate',
  'Utgående mva, salg av fisk og marine ressurser (11,11 %)':
    'Output VAT, sale of fish and marine resources (11.11%)',
  'Utgående mva, salg av fisk og marine ressurser':
    'Output VAT, sale of fish and marine resources',
  'Utgående mva, lav sats (12 %)': 'Output VAT, low rate (12%)',
  'Utgående mva, lav sats': 'Output VAT, low rate',
  'Avgiftsfri omsetning (0 %)': 'Zero-rated VAT-exempt turnover (0%)',
  'Avgiftsfri omsetning': 'Zero-rated VAT-exempt turnover',
  'Salg av klimakvoter og gull til næringsdrivende (0 %)':
    'Sale of emission allowances and gold to businesses (0%)',
  'Salg av klimakvoter og gull til næringsdrivende':
    'Sale of emission allowances and gold to businesses',
  'Utførsel av varer og tjenester (0 %)': 'Export of goods and services (0%)',
  'Utførsel av varer og tjenester': 'Export of goods and services',
  'Omsetning utenfor merverdiavgiftsloven': 'Turnover outside the VAT Act',
  'Innførsel av varer, høy sats (25 %), med fradragsrett':
    'Import of goods, standard rate (25%), deductible',
  'Innførsel av varer, høy sats, med fradragsrett': 'Import of goods, standard rate, deductible',
  'Innførsel av varer, høy sats (25 %), uten fradragsrett':
    'Import of goods, standard rate (25%), non-deductible',
  'Innførsel av varer, høy sats, uten fradragsrett':
    'Import of goods, standard rate, non-deductible',
  'Innførsel av varer, middels sats (15 %), med fradragsrett':
    'Import of goods, reduced rate (15%), deductible',
  'Innførsel av varer, middels sats, med fradragsrett': 'Import of goods, reduced rate, deductible',
  'Innførsel av varer, middels sats (15 %), uten fradragsrett':
    'Import of goods, reduced rate (15%), non-deductible',
  'Innførsel av varer, middels sats, uten fradragsrett':
    'Import of goods, reduced rate, non-deductible',
  'Innførsel av varer som det ikke skal beregnes mva av (0 %)':
    'Import of goods exempt from VAT calculation (0%)',
  'Innførsel av varer som det ikke skal beregnes mva av':
    'Import of goods exempt from VAT calculation',
  'Tjenester kjøpt fra utlandet, høy sats (25 %), med fradragsrett':
    'Services purchased abroad, standard rate (25%), deductible',
  'Tjenester kjøpt fra utlandet, høy sats, med fradragsrett':
    'Services purchased abroad, standard rate, deductible',
  'Tjenester kjøpt fra utlandet, høy sats (25 %), uten fradragsrett':
    'Services purchased abroad, standard rate (25%), non-deductible',
  'Tjenester kjøpt fra utlandet, høy sats, uten fradragsrett':
    'Services purchased abroad, standard rate, non-deductible',
  'Tjenester kjøpt fra utlandet, lav sats (12 %), med fradragsrett':
    'Services purchased abroad, low rate (12%), deductible',
  'Tjenester kjøpt fra utlandet, lav sats, med fradragsrett':
    'Services purchased abroad, low rate, deductible',
  'Tjenester kjøpt fra utlandet, lav sats (12 %), uten fradragsrett':
    'Services purchased abroad, low rate (12%), non-deductible',
  'Tjenester kjøpt fra utlandet, lav sats, uten fradragsrett':
    'Services purchased abroad, low rate, non-deductible',
  'Kjøp av klimakvoter og gull, høy sats (25 %), med fradragsrett':
    'Purchase of emission allowances and gold, standard rate (25%), deductible',
  'Kjøp av klimakvoter og gull, høy sats, med fradragsrett':
    'Purchase of emission allowances and gold, standard rate, deductible',
  'Kjøp av klimakvoter og gull, høy sats (25 %), uten fradragsrett':
    'Purchase of emission allowances and gold, standard rate (25%), non-deductible',
  'Kjøp av klimakvoter og gull, høy sats, uten fradragsrett':
    'Purchase of emission allowances and gold, standard rate, non-deductible',
  'Import og omvendt avgiftsplikt': 'Import and reverse charge',
};

/** NS 4102 standard and add-on chart-of-accounts descriptions (`chart.py`). */
export const ACCOUNT_DESCRIPTIONS_EN: TranslationDict = {
  'Melkekvote, kjøpt': 'Milk quota, purchased',
  'Utsatt skattefordel': 'Deferred tax asset',
  'Driftsbygninger (saldogruppe h)': 'Farm buildings (depreciation group h)',
  Jordbrukseiendom: 'Agricultural real estate',
  'Traktorer, maskiner og redskap (saldogruppe d)':
    'Tractors, machinery, and implements (depreciation group d)',
  'Vare- og lastebiler (saldogruppe c)': 'Vans and lorries (depreciation group c)',
  'Inventar og utstyr': 'Fixtures and equipment',
  'Kontormaskiner o.l. (saldogruppe a)': 'Office machines etc. (depreciation group a)',
  'Andeler i samvirke (Tine, Nortura, Felleskjøpet)':
    'Cooperative shares (Tine, Nortura, Felleskjøpet)',
  'Lager av innkjøpt fôr, gjødsel og såvarer': 'Inventory of purchased feed, fertiliser, and seeds',
  'Buskap (husdyr)': 'Livestock',
  'Forskuddsbetaling til leverandører': 'Prepayments to suppliers',
  'Egenproduserte varer til eget bruk (fôr, såkorn)':
    'Self-produced goods for own use (feed, seed grain)',
  Kundefordringer: 'Accounts receivable',
  'Andre kortsiktige fordringer / forskudd leverandører':
    'Other short-term receivables / supplier prepayments',
  'Krav på refusjon fra NAV': 'NAV refund receivables',
  'Fordringer på kortselskap og betalingsformidlere':
    'Receivables from card and payment processors',
  'Forskuddsbetalte kostnader': 'Prepaid expenses',
  Kontanter: 'Cash on hand',
  Bankinnskudd: 'Bank deposits',
  Aksjekapital: 'Share capital',
  'Annen egenkapital': 'Retained earnings / other equity',
  Privatkonto: 'Owner private account',
  'Udekket tap': 'Uncovered loss',
  'Utsatt skatt': 'Deferred tax liability',
  'Gjeld til kredittinstitusjoner': 'Debt to credit institutions',
  Pantelån: 'Mortgage loans',
  'Gjeld til eiere og styremedlemmer': 'Debt to owners and board members',
  'Kortsiktig gjeld til eiere og styremedlemmer': 'Short-term debt to owners and board members',
  'Påløpte renter': 'Accrued interest',
  'Annen langsiktig gjeld': 'Other long-term debt',
  'Kortsiktig gjeld til kredittinstitusjoner': 'Short-term debt to credit institutions',
  Leverandørgjeld: 'Accounts payable',
  'Betalbar skatt, ikke fastsatt': 'Tax payable, not assessed',
  Forskuddsskatt: 'Advance tax',
  'Utgående merverdiavgift': 'Output VAT',
  'Inngående merverdiavgift': 'Input VAT',
  'Oppgjørskonto merverdiavgift': 'VAT settlement account',
  'Skyldig arbeidsgiveravgift': "Employer's NIC (AGA) payable",
  'Påløpt arbeidsgiveravgift på feriepenger': "Accrued employer's NIC on holiday pay",
  'Avsatt utbytte': 'Declared dividend payable',
  'Forskudd fra kunder': 'Customer prepayments',
  'Gjeld til ansatte (utlegg og reiseregninger)': 'Payable to employees (expenses and travel)',
  'Skyldig lønn': 'Salaries payable',
  'Skyldige feriepenger': 'Holiday pay payable',
  'Skyldig OTP / pensjon': 'Mandatory occupational pension (OTP) payable',
  'Uopptjent inntekt': 'Deferred revenue',
  'Annen kortsiktig gjeld': 'Other short-term liabilities',
  'Salgsinntekt, avgiftspliktig høy sats': 'Sales revenue, standard VAT rate',
  'Salg av korn og frø (25 %)': 'Sale of grain and seeds (25%)',
  'Salg av høy, halm og grovfôr (25 %)': 'Sale of hay, straw, and roughage (25%)',
  'Salgsinntekt, avgiftspliktig middels sats': 'Sales revenue, reduced VAT rate',
  'Salg av poteter (15 %)': 'Sale of potatoes (15%)',
  'Salg av grønnsaker og urter (15 %)': 'Sale of vegetables and herbs (15%)',
  'Salgsinntekt, avgiftspliktig lav sats': 'Sales revenue, low VAT rate',
  'Salg av frukt (15 %)': 'Sale of fruit (15%)',
  'Salg av bær (15 %)': 'Sale of berries (15%)',
  'Salg av slakt (25 %)': 'Sale of slaughter animals (25%)',
  'Distriktstilskudd slakt (25 %)': 'District slaughter subsidy (25%)',
  'Salg av livdyr (25 %)': 'Sale of live animals (25%)',
  'Salg av melk (25 %)': 'Sale of milk (25%)',
  'Distriktstilskudd og grunntilskudd melk (25 %)': 'District and base milk subsidy (25%)',
  'Salg av egg og andre husdyrprodukter (15 %)': 'Sale of eggs and other livestock products (15%)',
  'Salg av ull og skinn (25 %)': 'Sale of wool and hides (25%)',
  'Leiekjøring og maskinarbeid (25 %)': 'Contract machinery work (25%)',
  'Salg av tømmer, ved og annet skogsvirke (25 %)': 'Sale of timber, firewood, and forestry (25%)',
  'Salgsinntekt, avgiftsfri (0 % mva)': 'Sales revenue, zero-rated (0% VAT)',
  'Salgsinntekt, utførsel (avgiftsfri)': 'Sales revenue, export (zero-rated)',
  'Salgsinntekt, unntatt merverdiavgift': 'Sales revenue, exempt from VAT (outside VAT Act)',
  'Uttak av planteprodukter til privat bruk': 'Withdrawal of crop produce for private use',
  'Uttak av slakt til privat bruk': 'Withdrawal of meat for private use',
  'Uttak av melk, egg og andre husdyrprodukter til privat bruk':
    'Withdrawal of milk, eggs, and livestock products for private use',
  'Uttak av ved og virke fra egen skog til privat bruk':
    'Withdrawal of firewood and timber from own forest for private use',
  'Uttak av stallplass og grovfôr til privat hest':
    'Withdrawal of stabling and roughage for private horse',
  'Produksjonstilskudd, areal og planteproduksjon': 'Production subsidy, acreage and crops',
  Kulturlandskapstilskudd: 'Cultural landscape subsidy',
  'Produksjonstilskudd, grovfôrareal': 'Production subsidy, roughage acreage',
  'Tilskudd til avløsning ved sykdom': 'Sickness relief worker subsidy',
  'Produksjonstilskudd, husdyr': 'Production subsidy, livestock',
  'Driftstilskudd melk': 'Milk operating grant',
  'Tilskudd til dyr på beite': 'Grazing livestock subsidy',
  'Andre tilskudd': 'Other subsidies',
  'Bunnfradrag og avkorting i tilskudd': 'Subsidy threshold deduction and reduction',
  'Jordleie, beiteleie og forpaktning (uten mva)': 'Land, pasture, and farm lease (VAT-exempt)',
  'Utleie av jakt og fiske (25 %)': 'Hunting and fishing rights rental (25%)',
  'Utleie av melkekvote (25 %)': 'Milk quota lease (25%)',
  'Gevinst ved avgang av driftsmidler': 'Gain on disposal of fixed assets',
  'Inntekt fra negativ saldo': 'Income from negative depreciation balance',
  'Annen driftsinntekt': 'Other operating income',
  'Erstatning for avlingsskade og tap av dyr': 'Crop damage and livestock loss compensation',
  'Skogfond frigitt (utbetalt fra skogfondskonto)': 'Forestry fund released (disbursed)',
  'Grovfôr og halm': 'Roughage and straw',
  'Annet fôr (mineraler, tilskuddsfôr)': 'Other feed (minerals, supplements)',
  'Beholdningsendring innkjøpt fôr, gjødsel og såvarer':
    'Inventory change: purchased feed, fertiliser, and seeds',
  'Beholdningsendring egenproduserte varer (fôr, korn, poteter)':
    'Inventory change: self-produced goods (feed, grain, potatoes)',
  'Forbruksmateriell (plast, strø, garn)': 'Consumables (wrap, bedding, twine)',
  Handelsgjødsel: 'Commercial fertiliser',
  Kalk: 'Lime',
  Konserveringsmidler: 'Preservatives',
  Avløserlag: 'Farm relief ring',
  Landbruksvikar: 'Agricultural replacement worker',
  'Beholdningsendring buskap': 'Inventory change: livestock',
  'Arbeidsgiveravgift av feriepenger': "Employer's NIC on holiday pay",
  'Refusjon av sykepenger': 'Sick pay refund (NAV)',
  'Refusjon av foreldrepenger og andre NAV-ytelser':
    'Parental leave and other NAV benefit refunds',
  'Gaver til ansatte': 'Employee gifts',
  'Kantinekostnad og overtidsmat': 'Canteen and overtime meals',
  'Yrkesskadeforsikring og personalforsikring': 'Occupational injury and staff insurance',
  'Obligatorisk tjenestepensjon (OTP)': 'Mandatory occupational pension (OTP)',
  'Avskrivning på bygninger og anlegg': 'Depreciation of buildings and facilities',
  'Avskrivning på transportmidler': 'Depreciation of vehicles',
  'Avskrivning på maskiner, inventar og utstyr': 'Depreciation of machinery and equipment',
  'Avskrivning på immaterielle eiendeler': 'Amortisation of intangible assets',
  'Nedskrivning av varige driftsmidler og immaterielle eiendeler':
    'Impairment of fixed and intangible assets',
  'Frakt og transportkostnad ved salg': 'Freight and delivery costs on sales',
  'Lys, varme og strøm': 'Lighting, heating, and electricity',
  'Renhold, renovasjon og andre lokalekostnader': 'Cleaning, waste disposal, and premises costs',
  'Leie av maskiner, inventar og utstyr': 'Rental of machinery and equipment',
  'Leasing og langtidsleie av bil': 'Vehicle leasing and long-term rental',
  'Leie av jord og beite (uten mva)': 'Lease of land and pasture (VAT-exempt)',
  Forpaktningsavgift: 'Farm tenancy fee',
  'Inventar, ikke aktivert (under 30 000 kr)': 'Equipment, expensed (under NOK 30,000)',
  'Datautstyr og PC, ikke aktivert (under 30 000 kr)': 'IT hardware and PCs, expensed (under NOK 30,000)',
  'Reparasjon og vedlikehold av bygninger': 'Building repairs and maintenance',
  'Reparasjon og vedlikehold av utstyr': 'Equipment repairs and maintenance',
  'Fremmed tjeneste (regnskap, revisjon, juridisk)':
    'External services (accounting, audit, legal)',
  'Honorar for økonomisk og juridisk bistand (advokat)': 'Financial and legal advisory fees',
  'Datakostnad og programvare': 'IT costs and software',
  'Aviser, tidsskrifter og faglitteratur': 'Newspapers, journals, and professional literature',
  'Møte, kurs og oppdatering': 'Meetings, courses, and training',
  Porto: 'Postage',
  'Vedlikehold av bil': 'Vehicle maintenance',
  'Forsikring og trafikkforsikringsavgift bil': 'Vehicle insurance and road traffic insurance tax',
  'Bruk av privat bil i næring (ENK)': 'Business use of private car (ENK)',
  'Bilgodtgjørelse, opplysningspliktig': 'Mileage allowance, reportable',
  'Reisekostnad, opplysningspliktig': 'Travel expenses, reportable',
  Reisekostnad: 'Travel expenses',
  'Diettkostnad, opplysningspliktig': 'Per diem allowances, reportable',
  'Diettkostnad, ikke opplysningspliktig': 'Per diem allowances, non-reportable',
  'Representasjon, fradragsberettiget': 'Client entertainment, deductible',
  'Representasjon, ikke fradragsberettiget': 'Client entertainment, non-deductible',
  'Kontingenter, fradragsberettiget': 'Membership dues, deductible',
  'Kontingenter, ikke fradragsberettiget': 'Membership dues, non-deductible',
  'Gaver, fradragsberettiget': 'Gifts, deductible',
  'Gaver, ikke fradragsberettiget': 'Gifts, non-deductible',
  Forsikringspremie: 'Insurance premiums',
  Øreavrunding: 'Rounding differences',
  'Avsetning til skogfond (trukket i tømmeroppgjør)': 'Forestry fund allocation (timber deduction)',
  'Annen kostnad, ikke fradragsberettiget': 'Other expenses, non-deductible',
  'Tap på fordringer': 'Bad-debt write-offs',
  'Tap ved avgang av driftsmidler': 'Loss on disposal of fixed assets',
  Rentekostnad: 'Interest expense',
  'Annen rentekostnad': 'Other interest expense',
  'Rentekostnad til foretak i samme konsern': 'Interest expense to group companies',
  'Betalbar skatt': 'Income tax payable',
  'Endring i utsatt skatt': 'Change in deferred tax',
  'Årsresultat overført egenkapital': 'Net profit transferred to equity',
  'Overføringer annen egenkapital': 'Transfers to retained earnings',
};

/** Deadlines, VAT periods, cash-flow forecast, and import-detect labels. */
export const DOMAIN_STATUS_AND_LABELS_EN: TranslationDict = {
  // VAT period types & categories (`domain/mva/periods.py`, `naering.py`)
  Månedlig: 'Monthly',
  'Annenhver måned (vanlig)': 'Bi-monthly (standard)',
  'Kvartalsvis (omvendt avgiftsplikt)': 'Quarterly (reverse charge)',
  Årlig: 'Annual',
  'Alminnelig næring': 'General business',
  'Primærnæring (jord, skog, fiske)': 'Primary industry (agriculture, forestry, fishing)',
  Kompensasjon: 'VAT compensation',
  'Omvendt avgiftsplikt': 'Reverse charge',
  'E-handel (VOEC)': 'E-commerce (VOEC)',

  // Deadline statuses, links & notes (`lib/frister.ts`, `domain/frister/`)
  'Sendt fra Myntos': 'Submitted from Myntos',
  'Sendt fra et annet program': 'Submitted from another program',
  'Mottatt i Regnskapsregisteret': 'Received by Regnskapsregisteret',
  'Levert (Skatteetaten)': 'Filed (Skatteetaten)',
  'Ikke sendt ennå': 'Not submitted yet',
  Beregnet: 'Calculated',
  'Til mva-meldingen': 'Go to VAT return',
  'Til a-meldingen': 'Go to A-melding',
  'Til sammenstillingsoppgaven': 'Go to annual income summary',
  'Til skattemeldingen': 'Go to tax return',
  'Til aksjonærregisteroppgaven': 'Go to shareholder register',
  'Til årsregnskapet': 'Go to annual accounts',
  'Beløpet fastsetter Skatteetaten, og Myntos vet ikke hva det er. Har selskapet ingen forskuddsskatt, er det ingenting å betale.':
    'Skatteetaten determines the amount, and Myntos does not know it. If the company has no advance tax assessed, there is nothing to pay.',
  'Forskuddsskatten er innehaverens egen. Beløpet fastsetter Skatteetaten, og Myntos vet ikke hva det er. Er den under 2 000 kroner, betales alt 15. juni.':
    "Advance tax belongs to the sole proprietor personally. Skatteetaten determines the amount, and Myntos does not know it. If it is under NOK 2,000, the full amount is due on 15 June.",
  'Myntos sender skattemeldingen bare for AS og ENK ennå.':
    'Myntos currently only files tax returns for AS and ENK companies.',
  'Det er innehaverens egen skattemelding, med næringsspesifikasjonen. Myntos sender næringsdelen til din personlige skattemelding, så du kan fullføre private poster på skatteetaten.no.':
    "This is the sole proprietor's personal tax return including the business specification. Myntos submits the business section to your personal return so you can complete personal items on skatteetaten.no.",
  'Lovpålagt årsoppgave til hver ansatt (skatteforvaltningsloven § 7-12). Last ned PDF per ansatt fra a-meldingssiden.':
    'Statutory annual summary for each employee (Tax Administration Act § 7-12). Download one PDF per employee from the A-melding page.',
  'Perioden er fra før regnskapet i Myntos begynner. Er meldingen sendt fra et annet program, kan du si det på mva-siden.':
    'This period predates your books in Myntos. If the return was filed from another program, you can mark it on the VAT page.',

  // Cash-flow forecast categories & fixed descriptions (`domain/likviditet/service.py`)
  Kundefordring: 'Accounts receivable',
  'Fast faktura': 'Recurring invoice',
  'Skyldig nettolønn (konto 2930)': 'Net salaries payable (account 2930)',
  'Skyldig forskuddstrekk (konto 2600)': 'Withholding tax payable (account 2600)',

  // Import file format labels (`saft/detect.py`)
  'Komplett eksport (SAF-T og bilag)': 'Complete export (SAF-T and vouchers)',
  'Kronel regnskapsdump (ZIP med bilag og PDF-er)':
    'Kronel accounting dump (ZIP with vouchers and PDFs)',
  'Myntos regnskapsdump (ZIP med bilag og PDF-er)':
    'Myntos accounting dump (ZIP with vouchers and PDFs)',
  'Tripletex Årsregnskap (CSV-eksport)': 'Tripletex annual accounts (CSV export)',
  'Bilagsutskrift med vedlegg (PDF fra Tripletex)': 'Voucher printout with attachments (Tripletex PDF)',
  'SIE4 regnskapsfil (.se / .si)': 'SIE4 accounting file (.se / .si)',
  'GBAT10 regnskapsfil': 'GBAT10 accounting file',
  'Hovedbok / bilagsjournal (CSV)': 'General ledger / voucher journal (CSV)',
  'Hovedbok / bilagsjournal (Excel)': 'General ledger / voucher journal (Excel)',
  'Saldobalanse (CSV)': 'Trial balance (CSV)',
  'Saldobalanse (Excel)': 'Trial balance (Excel)',
  'Kunder / leverandører (CSV)': 'Customers / suppliers (CSV)',
  'Kunder / leverandører (Excel)': 'Customers / suppliers (Excel)',
  'Produkter / varer (CSV)': 'Products / items (CSV)',
  'Produkter / varer (Excel)': 'Products / items (Excel)',
  'Salgsfakturaer (CSV)': 'Sales invoices (CSV)',
  'Salgsfakturaer (Excel)': 'Sales invoices (Excel)',
  'Utgifter / leverandørfakturaer (CSV)': 'Expenses / supplier invoices (CSV)',
  'Utgifter / leverandørfakturaer (Excel)': 'Expenses / supplier invoices (Excel)',
  'Bilagsarkiv (ZIP med PDF/bilder)': 'Voucher archive (ZIP with PDFs/images)',
  'Kontoutskrift fra bank (camt.053)': 'Bank statement (camt.053)',
  'EHF-faktura / kreditnota (XML)': 'EHF invoice / credit note (XML)',
  'Mva-melding fra Altinn (XML)': 'VAT return from Altinn (XML)',
  'A-melding avstemmingsrapport (A07)': 'A-melding reconciliation report (A07)',
  'Ikke gjenkjent format': 'Unrecognised format',

  // Country optgroups (`lib/countries.ts`)
  'Alle land': 'All countries',

  // Subledger settlement category notes (used dynamically on /bank/ and /kontantstrom/)
  'Innbetaling fra en kunde som gjør opp en åpen kundefordring på konto 1500 uten mva, for eksempel fra inngående balanse. Velg kunden slik at kundereskontroen går i null. For fakturaer utstedt i Myntos fører du innbetalingen mot fakturaen i stedet.':
    'Incoming payment from a customer that settles an open receivable on account 1500 without VAT, for example from an opening balance. Select the customer so the customer subledger zeroes out. For invoices issued in Myntos, post the payment against the invoice instead.',
  'Betaling til en leverandør som gjør opp åpen leverandørgjeld på konto 2400 uten mva, for eksempel fra inngående balanse. Velg leverandøren slik at leverandørreskontroen går i null. For leverandørfakturaer registrert i Myntos fører du betalingen mot leverandørfakturaen i stedet.':
    'Outgoing payment to a supplier that settles open accounts payable on account 2400 without VAT, for example from an opening balance. Select the supplier so the supplier subledger zeroes out. For supplier invoices recorded in Myntos, post the payment against the supplier invoice instead.',
};

const { 'Manuelt bilag': _manueltBilag, ...SPECIAL_VOUCHER_LABELS_FOR_COMMON } =
  SPECIAL_VOUCHER_LABELS_EN;
const { Forskuddsskatt: _cashFlowForskuddsskatt, ...CASH_FLOW_LABELS_FOR_COMMON } =
  CASH_FLOW_LABELS_EN;
const {
  Periodisering: _periodisering,
  'Lån og utbytte': _laanOgUtbytte,
  ...JOURNAL_DESCRIPTIONS_FOR_COMMON
} = JOURNAL_DESCRIPTIONS_EN;

export const LEDGER_CATALOG_EXACT: TranslationDict = {
  ...SPECIAL_VOUCHER_LABELS_FOR_COMMON,
  ...CASH_FLOW_LABELS_FOR_COMMON,
  ...JOURNAL_DESCRIPTIONS_FOR_COMMON,
  ...TAX_CODE_DESCRIPTIONS_EN,
  ...ACCOUNT_DESCRIPTIONS_EN,
  ...DOMAIN_STATUS_AND_LABELS_EN,
};

function translateMvaTerminPart(raw: string): string {
  const fullYear = /^Hele (\d{4})$/.exec(raw);
  if (fullYear) return `Full year ${fullYear[1]}`;
  const termRange = /^(\d+)\. termin (\d{4}) \(([^)]+)\)$/.exec(raw);
  if (termRange) {
    return `Term ${termRange[1]} ${termRange[2]} (${enMonthSpan(termRange[3]!)})`;
  }
  const monthYear = /^([A-Za-zæøåÆØÅ]+) (\d{4})$/.exec(raw);
  if (monthYear && ownLookup(NB_FULL_MONTHS, monthYear[1]!.toLowerCase()) !== undefined) {
    return `${enMonth(monthYear[1]!)} ${monthYear[2]}`;
  }
  return raw;
}

export const LEDGER_CATALOG_PATTERNS: readonly PatternRule[] = [
  // Derived cash-flow reversals: "Refusjon: varekjøp" / "Kreditnota: salg med 25 % mva"
  {
    pattern: /^(Refusjon|Kreditnota): (.+)$/,
    replace: (full, prefix, rest) => {
      const hit = ownLookup(CASH_FLOW_LOOKUP_LOWER, rest.trim().toLowerCase());
      if (!hit) return full;
      const enPrefix = prefix === 'Refusjon' ? 'Refund' : 'Credit note';
      return `${enPrefix}: ${lowercaseInitialUnlessAcronym(hit)}`;
    },
  },
  // Formatted VAT-only import codes: "Kode 14 (ren mva · 25 %) – Mva betalt ved innførsel, høy sats"
  {
    pattern: /^(?:Kode|Code) (14|15) \((?:ren mva|VAT only) · (\d+(?:[.,]\d+)?) ?%\)(?: – (.+))?$/,
    replace: (full, code, rate, desc) => {
      const head = `Code ${code} (VAT only · ${rate.replace(',', '.')}%)`;
      if (!desc) return head;
      const enDesc = ownLookup(TAX_CODE_DESCRIPTIONS_EN, desc.trim());
      return enDesc ? `${head} – ${enDesc}` : full;
    },
  },
  {
    pattern: /^(?:Kode|Code) (14|15) \((?:ren mva|VAT only)\)(?: – (.+))?$/,
    replace: (full, code, desc) => {
      const head = `Code ${code} (VAT only)`;
      if (!desc) return head;
      const enDesc = ownLookup(TAX_CODE_DESCRIPTIONS_EN, desc.trim());
      return enDesc ? `${head} – ${enDesc}` : full;
    },
  },
  // Formatted tax code select options: "1: 25 % – Inngående mva, høy sats" or "0: Ingen merverdiavgiftsbehandling"
  {
    pattern: /^(\d+): (\d+(?:,\d+)?) % – (.+)$/,
    replace: (full, code, rate, desc) => {
      const enDesc = ownLookup(TAX_CODE_DESCRIPTIONS_EN, desc.trim());
      if (!enDesc) return full;
      return `${code}: ${rate.replace(',', '.')}% – ${enDesc}`;
    },
  },
  {
    pattern: /^(\d+): (.+)$/,
    replace: (full, code, desc) => {
      const enDesc = ownLookup(TAX_CODE_DESCRIPTIONS_EN, desc.trim());
      if (!enDesc) return full;
      return `${code}: ${enDesc}`;
    },
  },
  // Account code + description: "3000 Salgsinntekt, avgiftspliktig høy sats" or "3000 – Salgsinntekt..."
  {
    pattern: /^(\d{4})(\s+–\s+|\s+)(.+)$/,
    replace: (full, num, sep, desc) => {
      const trimmed = desc.trim();
      const enDesc = ownLookup(ACCOUNT_DESCRIPTIONS_EN, trimmed) ?? ownLookup(CASH_FLOW_LABELS_EN, trimmed);
      if (!enDesc) return full;
      return `${num}${sep}${enDesc}`;
    },
  },
  // Statutory deadlines (`domain/frister/service.py` & `rules.py`)
  {
    pattern: /^Mva-melding for ([^,]+?)(?:, (.+))?$/,
    replace: (_m, terminPart, naeringPart) => {
      const enTermin = translateMvaTerminPart(terminPart.trim());
      if (naeringPart) {
        const trimmedNaering = naeringPart.trim();
        const enNaering = ownLookup(NB_NAERING_LABELS, trimmedNaering) ?? trimmedNaering;
        return `VAT return for ${enTermin}, ${enNaering}`;
      }
      return `VAT return for ${enTermin}`;
    },
  },
  {
    pattern: /^A-melding for ([A-Za-zæøåÆØÅ]+) (\d{4})$/,
    replace: (_m, mon, year) => `A-melding for ${enMonth(mon)} ${year}`,
  },
  {
    pattern: /^Sammenstillingsoppgave til ansatte for (\d{4})$/,
    replace: 'Annual employee income summary for $1',
  },
  {
    pattern: /^Aksjonærregisteroppgaven for (\d{4})$/,
    replace: 'Shareholder register return for $1',
  },
  {
    pattern: /^Forskuddsskatt for (\d{4}), (\d+)\. termin$/,
    replace: 'Advance tax for $1, instalment $2',
  },
  {
    pattern: /^Skattemeldingen for (\d{4})$/,
    replace: 'Tax return for $1',
  },
  {
    pattern: /^Årsregnskapet for (\d{4})$/,
    replace: 'Annual accounts for $1',
  },
  {
    pattern: /^Frist fra Skatteetaten \((.+)\)$/,
    replace: 'Deadline from Skatteetaten ($1)',
  },
  {
    pattern: /^Utsatt frist bekreftet av Skatteetaten \(opprinnelig (\d{2}\.\d{2}\.\d{4})\)\.$/,
    replace: (_m, d) => `Extended deadline confirmed by Skatteetaten (originally ${enDmyDate(d)}).`,
  },
  // Deadline distance (`lib/frister.ts`)
  {
    pattern: /^om (\d+) dager$/,
    replace: 'in $1 days',
  },
  {
    pattern: /^(\d+) dager siden$/,
    replace: '$1 days ago',
  },
  // VAT termin standalone labels
  {
    pattern: /^(\d+)\. termin (\d{4}) \(([^)]+)\)$/,
    replace: (_m, idx, year, span) => `Term ${idx} ${year} (${enMonthSpan(span)})`,
  },
  {
    pattern: /^Hele (\d{4})$/,
    replace: 'Full year $1',
  },
  // Month + Year ("januar 2026" / "Januar 2026")
  {
    pattern:
      /^(januar|februar|mars|april|mai|juni|juli|august|september|oktober|november|desember) (\d{4})$/i,
    replace: (_m, mon, year) => `${enMonth(mon)} ${year}`,
  },
  // Cash-flow forecast warnings (`domain/likviditet/service.py`)
  {
    pattern:
      /^Nåværende banksaldo er allerede negativ \((.+?) kr\), og laveste forventede saldo i perioden er (.+?) kr \((\d{2}\.\d{2}\.\d{4})\)\.$/,
    replace: (_m, cur, low, d) =>
      `Current bank balance is already negative (${enKrNumber(cur)}), and the lowest projected balance in the period is ${enKrNumber(low)} (${enDmyDate(d)}).`,
  },
  {
    pattern:
      /^Forventet banksaldo går under 0 kr og når (.+?) kr den (\d{2}\.\d{2}\.\d{4})\. Følg opp utestående kundefordringer eller planlegg likviditetsbuffer i god tid\.$/,
    replace: (_m, low, d) =>
      `Projected bank balance drops below NOK 0, reaching ${enKrNumber(low)} on ${enDmyDate(d)}. Follow up on unpaid customer invoices or plan a cash buffer in good time.`,
  },
  {
    pattern:
      /^Du har (.+?) kr i forfalte kundefordringer som ikke er medregnet i prognosen\. Følg opp innbetalingene eller send purring under Faktura\.$/,
    replace: (_m, amt) =>
      `You have ${enKrNumber(amt)} in overdue customer receivables not included in the forecast. Follow up on payments or send a reminder under Invoices.`,
  },
  {
    pattern:
      /^Du har (.+?) kr i forfalte utbetalinger som ikke er registrert betalt ennå\. Disse kommer i tillegg til utbetalingene i prognosen\.$/,
    replace: (_m, amt) =>
      `You have ${enKrNumber(amt)} in overdue outgoing payments not yet recorded as paid. These come in addition to the outflows in the forecast.`,
  },
  // Cash-flow forecast event descriptions (`domain/likviditet/service.py`)
  {
    pattern: /^Skyldig arbeidsgiveravgift (.+) \(konto 2770\)$/,
    replace: (_m, term) => `Employer's NIC (AGA) payable ${translateMvaTerminPart(term)} (account 2770)`,
  },
  {
    pattern: /^Lønnsutbetaling ([A-Za-zæøåÆØÅ]+) (\d{4}) \(bokført\)$/,
    replace: (_m, mon, yr) => `Salary payout ${enMonth(mon)} ${yr} (posted)`,
  },
  {
    pattern: /^Forskuddstrekk ([A-Za-zæøåÆØÅ]+) (\d{4}) \(bokført\)$/,
    replace: (_m, mon, yr) => `Withholding tax ${enMonth(mon)} ${yr} (posted)`,
  },
  {
    pattern: /^Arbeidsgiveravgift (.+) \(bokført\)$/,
    replace: (_m, term) => `Employer's NIC (AGA) ${translateMvaTerminPart(term)} (posted)`,
  },
  {
    pattern: /^Beregnet lønnsutbetaling ([A-Za-zæøåÆØÅ]+) (\d{4})$/,
    replace: (_m, mon, yr) => `Estimated salary payout ${enMonth(mon)} ${yr}`,
  },
  {
    pattern: /^Beregnet forskuddstrekk ([A-Za-zæøåÆØÅ]+) (\d{4})$/,
    replace: (_m, mon, yr) => `Estimated withholding tax ${enMonth(mon)} ${yr}`,
  },
  {
    pattern: /^Beregnet arbeidsgiveravgift (.+)$/,
    replace: (_m, term) => `Estimated employer's NIC (AGA) ${translateMvaTerminPart(term)}`,
  },
  {
    // Invoice number (`doc_no` / `inv.invoice_number`) is a single token containing
    // at least one digit, never multi-word prose like "Faktura med KID, purringer, ...".
    pattern: /^Faktura (\S*\d\S*), (.+)$/,
    replace: 'Invoice $1, $2',
  },
  {
    pattern: /^Leverandørfaktura (\S*\d\S*), (.+)$/,
    replace: 'Supplier invoice $1, $2',
  },
  {
    pattern: /^Leverandørkreditnota (\S*\d\S*), (.+)$/,
    replace: 'Supplier credit note $1, $2',
  },
];
