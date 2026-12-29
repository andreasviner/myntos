/**
 * English translation bundle for `/kontohjelp/` (Account Help, NS 4102 chart
 * lookup, accounting glossary, and help article directory).
 *
 * Covers every static string on `/kontohjelp/`, all dynamic UI copy and regex
 * patterns in `kontohjelp.astro` and `kontohjelp.ts`, all 63 backend Kontohjelp
 * booking scenarios, all 41 Regnskapsordbok glossary entries, and all 180
 * standard/agricultural NS 4102 account descriptions.
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { EN_COMMON } from '../common';
import { ACCOUNT_DESCRIPTIONS_EN } from '../ledger_catalog';
import { GLOSSARY_SHARED_EXACT, GLOSSARY_SHARED_PATTERNS } from './glossary_shared';

const HELP_TOPIC_LABELS: Record<string, string> = {
  'Alle temaer': 'All topics',
  'Oversikt og frister': 'Overview and deadlines',
  'Bokfør og bilag': 'Post and vouchers',
  'Reise og kjørebok': 'Travel and mileage log',
  'Regnskap og budsjett': 'Financial reports and budget',
  'Analyse og KI-revisor': 'Analysis and AI auditor',
  'Faktura, tilbud og timer': 'Invoices, quotes, and time',
  'Kunder og leverandører': 'Customers and suppliers',
  'Årsavslutning og periodisering': 'Year-end closing and accruals',
  'Aksjonærregister (RF-1086)': 'Shareholder register (RF-1086)',
  'Avdelinger og prosjekter': 'Departments and projects',
  'SAF-T og eksport': 'SAF-T and export',
  'Selskap og tilgang': 'Company and access',
  'KI og integrasjoner': 'AI and integrations',
};

const ACCOUNT_DESCRIPTIONS: Record<string, string> = {
  'Inventar og utstyr': 'Furniture, fixtures and equipment',
  'Annen egenkapital': 'Other equity',
  Privatkonto: "Owner's equity / private account (ENK)",
  'Gjeld til kredittinstitusjoner': 'Debt to financial institutions',
  'Betalbar skatt, ikke fastsatt': 'Tax payable, not yet assessed',
  Forskuddstrekk: 'Withholding tax (forskuddstrekk)',
  'Salgsinntekt, avgiftspliktig høy sats': 'Sales revenue, taxable standard rate (25%)',
  'Salgsinntekt, avgiftspliktig middels sats': 'Sales revenue, taxable reduced rate (15%)',
  'Salgsinntekt, avgiftspliktig lav sats': 'Sales revenue, taxable low rate (12%)',
  'Salgsinntekt, utførsel (avgiftsfri)': 'Sales revenue, exports (zero-rated)',
  Varekjøp: 'Purchases of goods (COGS)',
  Arbeidsgiveravgift: "Employer's national insurance contribution (AGA)",
  'Leie av lokaler': 'Rent of premises',
  'Lys, varme og strøm': 'Electricity, heating, and utilities',
  'Verktøy og inventar': 'Tools, fixtures, and equipment',
  'Datakostnad og programvare': 'IT and software expenses',
  'Annen driftskostnad': 'Other operating expenses',
  'Tap på fordringer': 'Bad debt write-offs',
  'Betalbar skatt': 'Payable income tax',
  'Årsresultat overført egenkapital': 'Net profit/loss transferred to equity',
  'Overføringer annen egenkapital': 'Transfers to/from other equity',
  'Driftsbygninger (saldogruppe h)': 'Farm and commercial buildings (depreciation group h)',
  'Lager av innkjøpt fôr, gjødsel og såvarer': 'Inventory of purchased feed, fertiliser, and seed',
  'Salg av korn og frø (25 %)': 'Sale of grain and seed (25% VAT)',
  'Salg av høy, halm og grovfôr (25 %)': 'Sale of hay, straw, and roughage (25% VAT)',
  'Salg av poteter (15 %)': 'Sale of potatoes (15% VAT)',
  'Salg av grønnsaker og urter (15 %)': 'Sale of vegetables and herbs (15% VAT)',
  'Salg av frukt (15 %)': 'Sale of fruit (15% VAT)',
  'Salg av bær (15 %)': 'Sale of berries (15% VAT)',
  'Salg av slakt (25 %)': 'Sale of livestock for slaughter (25% VAT)',
  'Distriktstilskudd slakt (25 %)': 'Regional slaughter subsidy (25% VAT)',
  'Salg av livdyr (25 %)': 'Sale of live animals (25% VAT)',
  'Salg av melk (25 %)': 'Sale of milk (25% VAT)',
  'Distriktstilskudd og grunntilskudd melk (25 %)': 'Regional and base milk subsidy (25% VAT)',
  'Salg av egg og andre husdyrprodukter (15 %)': 'Sale of eggs and other animal products (15% VAT)',
  'Salg av ull og skinn (25 %)': 'Sale of wool and hides (25% VAT)',
  'Leiekjøring og maskinarbeid (25 %)': 'Contract farming and machinery work (25% VAT)',
  'Salg av tømmer, ved og annet skogsvirke (25 %)': 'Sale of timber, firewood, and forestry products (25% VAT)',
  'Uttak av planteprodukter til privat bruk': 'Private withdrawal of crop products',
  'Uttak av slakt til privat bruk': 'Private withdrawal of meat/slaughter',
  'Uttak av melk, egg og andre husdyrprodukter til privat bruk':
    'Private withdrawal of milk, eggs, and other animal products',
  'Uttak av ved og virke fra egen skog til privat bruk': 'Private withdrawal of firewood and timber from own forest',
  'Uttak av stallplass og grovfôr til privat hest': 'Private withdrawal of stabling and forage for private horse',
  'Produksjonstilskudd, areal og planteproduksjon': 'Production subsidies, acreage and crop production',
  'Produksjonstilskudd, grovfôrareal': 'Production subsidy, forage acreage',
  Avløsertilskudd: 'Relief worker subsidy (avløsertilskudd)',
  'Tilskudd til avløsning ved sykdom': 'Sick-leave farm relief subsidy',
  'Driftstilskudd melk': 'Dairy operating subsidy',
  'Bunnfradrag og avkorting i tilskudd': 'Base deduction and reductions in subsidies',
  'Jordleie, beiteleie og forpaktning (uten mva)': 'Land lease, grazing lease, and tenancy (no VAT)',
  'Utleie av jakt og fiske (25 %)': 'Hunting and fishing rights rental (25% VAT)',
  'Utleie av melkekvote (25 %)': 'Milk quota leasing income (25% VAT)',
  'Erstatning for avlingsskade og tap av dyr': 'Compensation for crop damage and livestock loss',
  'Skogfond frigitt (utbetalt fra skogfondskonto)': 'Forestry fund released (paid out from Skogfond account)',
  Kraftfôr: 'Concentrated animal feed',
  'Annet fôr (mineraler, tilskuddsfôr)': 'Other feed (minerals, feed supplements)',
  'Beholdningsendring innkjøpt fôr, gjødsel og såvarer':
    'Inventory change: purchased feed, fertiliser, and seed',
  'Medisin til dyr': 'Veterinary medicines',
  'Forbruksmateriell (plast, strø, garn)': 'Consumables (bale wrap, bedding, twine)',
  Kalk: 'Agricultural lime',
  Konserveringsmidler: 'Silage preservatives',
  Veterinær: 'Veterinary services',
  'Inseminering og sædavgift': 'Artificial insemination and breeding fees',
  Husdyrkontroll: 'Livestock recording and milk testing (Husdyrkontroll)',
  Avløserlag: 'Farm relief cooperative (avløserlag)',
  Landbruksvikar: 'Agricultural relief worker (landbruksvikar)',
  'Beholdningsendring buskap': 'Change in livestock inventory',
  'Leie av jord og beite (uten mva)': 'Lease of farmland and pasture (no VAT)',
  'Leie av melkekvote': 'Lease of milk quota',
  'Avsetning til skogfond (trukket i tømmeroppgjør)':
    'Allocation to forestry fund / Skogfond (deducted in timber settlement)',
  'Avskrivning på bygninger og anlegg': 'Depreciation of buildings and plant',
  'Avskrivning på maskiner, inventar og utstyr': 'Depreciation of machinery, fixtures, and equipment',
  'Uopptjent inntekt': 'Deferred (unearned) revenue',
  'Bilgodtgjørelse, opplysningspliktig': 'Mileage allowance, reportable on A-melding',
  'Reisekostnad, opplysningspliktig': 'Travel expenses, reportable on A-melding',
  'Diettkostnad, opplysningspliktig': 'Per diem allowance, reportable on A-melding',
  'Diettkostnad, ikke opplysningspliktig': 'Meals on business travel, non-reportable',
  'Gjeld til ansatte (utlegg og reiseregninger)':
    'Amounts owed to employees (expense outlays and travel claims)',
  Feriepenger: 'Holiday pay (feriepenger)',
  'Arbeidsgiveravgift av feriepenger': "Employer's NIC (AGA) on holiday pay",
  'Påløpt arbeidsgiveravgift på feriepenger': "Accrued employer's NIC (AGA) on holiday pay",
  'Skyldig OTP / pensjon': 'OTP / pension payable',
  'Krav på refusjon fra NAV': 'NAV reimbursement receivable',
  'Refusjon av sykepenger': 'Sick-pay reimbursement (NAV)',
  'Refusjon av foreldrepenger og andre NAV-ytelser':
    'Parental-leave and other NAV benefit reimbursements',
  Pantelån: 'Mortgage / secured loan',
  'Gjeld til eiere og styremedlemmer': 'Debt to shareholders and board members',
  'Kortsiktig gjeld til kredittinstitusjoner': 'Short-term debt to financial institutions',
  'Avsatt utbytte': 'Proposed / accrued dividends',
  'Kontormaskiner o.l. (saldogruppe a)': 'Office equipment and computers (depreciation group a)',
  'Gaver til ansatte': 'Gifts to employees',
  'Kantinekostnad og overtidsmat': 'Canteen costs and overtime meals',
  'Yrkesskadeforsikring og personalforsikring':
    'Occupational injury and employee insurance',
  'Frakt og transportkostnad ved salg': 'Freight and outbound shipping costs',
  'Renhold, renovasjon og andre lokalekostnader':
    'Cleaning, waste collection, and other premises costs',
  'Leie av maskiner, inventar og utstyr': 'Rental of machinery, fixtures, and equipment',
  'Leasing og langtidsleie av bil': 'Car leasing and long-term vehicle rental',
  'Inventar, ikke aktivert (under 30 000 kr)':
    'Furniture and fixtures, expensed (under NOK 30,000)',
  'Datautstyr og PC, ikke aktivert (under 30 000 kr)':
    'IT equipment and PCs, expensed (under NOK 30,000)',
  'Reparasjon og vedlikehold av bygninger': 'Repair and maintenance of buildings',
  'Reparasjon og vedlikehold av utstyr': 'Repair and maintenance of equipment',
  'Honorar for økonomisk og juridisk bistand (advokat)':
    'Fees for financial and legal advice (lawyers)',
  'Møte, kurs og oppdatering': 'Meetings, courses, and professional development',
  'Representasjon, fradragsberettiget': 'Client entertainment (representasjon), tax-deductible',
  'Representasjon, ikke fradragsberettiget':
    'Client entertainment (representasjon), non-deductible',
  'Kontingenter, fradragsberettiget': 'Membership dues, tax-deductible',
  'Gaver, fradragsberettiget': 'Gifts, tax-deductible',
  'Fordringer på kortselskap og betalingsformidlere':
    'Receivables from card acquirers and payment providers',
  Forskuddsskatt: 'Advance tax (forskuddsskatt)',
};

const EXACT: Record<string, string> = {
  // --- Spread account descriptions & help topic headings first so explicit entries below win ---
  ...ACCOUNT_DESCRIPTIONS,
  ...HELP_TOPIC_LABELS,

  // --- Page title, hero & Ask-Me-Anything box ---
  'Hjelp og Kontohjelp (NS 4102): spør KI eller søk | Myntos':
    'Help and Account Help (NS 4102): ask AI or search | Myntos',
  'Spør om hva som helst': 'Ask anything',
  'Kontoer, mva-regler, frister eller hvordan du gjør noe i Myntos.':
    'Accounts, VAT rules, deadlines, or how to do something in Myntos.',
  'Still et spørsmål eller søk etter konto, mva eller hjelpeartikkel':
    'Ask a question or search for an account, VAT rule, or help article',
  'Spør om konto, mva og frister, eller søk på f.eks. 7770, EHF …':
    'Ask about accounts, VAT, and deadlines, or search e.g. 7770, EHF …',
  'Søker i Kontohjelp og alle hjelpeartikler med en gang.':
    'Searches Account Help and all help articles immediately.',
  'for å spørre Myntos KI direkte.': 'to ask Myntos AI directly.',
  'Tilpass til selskapet': 'Tailor to your company',
  'Vanlige spørsmål og oppslag': 'Common questions and lookups',

  // --- Quick-prompt chips ---
  'Programvare utland': 'Foreign software',
  Overtidsmat: 'Overtime meals',
  Hjemmekontor: 'Home office',
  'PC under 30 000': 'PC under NOK 30,000',
  Kjørebok: 'Mileage log',
  'EHF-faktura': 'EHF e-invoice',

  // --- Mode tabs & explorer controls ---
  Oppslagsverk: 'Reference guides',
  'Kontoplan (NS 4102)': 'Chart of accounts (NS 4102)',
  'Åpne full KI-chat →': 'Open full AI chat →',
  'Tøm svar': 'Clear answer',
  'Nullstill søk': 'Reset search',
  'Filtrer i oppslagsverket': 'Filter reference guides',
  'Filtrer kontoer, situasjoner eller begreper …':
    'Filter accounts, scenarios, or glossary terms …',
  'Selskapsform:': 'Company type:',
  'Filtrer på selskapsform': 'Filter by company type',
  'Lukk oppslag': 'Close guide',
  'Vis alle situasjoner': 'Show all scenarios',
  'Filtrer på kontoklasse': 'Filter by account class',
  'Alle klasser': 'All classes',
  '1 Eiendeler': '1 Assets',
  '2 EK/gjeld': '2 Equity/Liab.',
  '3 Inntekt': '3 Revenue',
  '4 Varer': '4 Goods',
  '5 Lønn': '5 Payroll',
  '6 Drift': '6 Operating',
  '7 Drift': '7 Operating',
  '8 Finans': '8 Finance',

  // --- Card labels, badges & dynamic script copy ---
  'MVA:': 'VAT:',
  'Eksempel:': 'Example:',
  'Alternativer:': 'Alternatives:',
  'Skattefradrag: Ja': 'Tax-deductible: Yes',
  'Skattefradrag: Delvis / vilkår': 'Tax-deductible: Partial / conditional',
  'Skattefradrag: Nei': 'Tax-deductible: No',
  'AS og ENK': 'AS and ENK',
  'Gjelder AS': 'Applies to AS',
  'Gjelder ENK': 'Applies to ENK',
  'MVA-registrert': 'VAT-registered',
  'Ikke mva-registrert': 'Not VAT-registered',
  'Aktiv i din kontoplan': 'Active in your chart of accounts',
  'Legg til på Kontoplan →': 'Add in Chart of accounts →',
  Eiendel: 'Asset',
  'Egen konto': 'Custom account',
  Standardkonto: 'Standard account',
  'Relevante hjelpeartikler': 'Relevant help articles',
  'Kunne ikke laste hjelpeartikkelen.': 'Could not load the help article.',
  'Rollen din kan søke i Kontohjelp og hjelpeartikler, men ikke starte KI-chat.':
    'Your role can search Account Help and help articles, but cannot start AI chat.',
  'Ingen bokføringssituasjoner matchet søket. Prøv et kortere ord eller se Kontoplan (NS 4102).':
    'No booking scenarios matched your search. Try a shorter keyword or browse Chart of accounts (NS 4102).',
  'Ingen kontoer matchet filteret.': 'No accounts matched the filter.',
  'Ingen begreper i regnskapsordboken matchet søket.':
    'No terms in the accounting glossary matched your search.',
  'Selskapet er ikke mva-registrert: bruk kode 0 (ingen mva) ved ordinære kjøp og salg. Merk at kjøp av fjernleverbare tjenester fra utlandet over 2 000 kr i kvartalet likevel utløser omvendt avgiftsplikt.':
    'The company is not VAT-registered: use code 0 (no VAT) on ordinary purchases and sales. Note that purchases of remotely deliverable services from abroad over NOK 2,000 per quarter still trigger reverse-charge VAT.',
  'Kontohjelp og regnskapsordbok': 'Account Help and accounting glossary',
  'Søk i vanlige bokføringssituasjoner, NS 4102-kontoplanen, ordboken og hjelpeartiklene.':
    'Search common bookkeeping scenarios, the NS 4102 chart of accounts, the glossary, and help articles.',

  // --- Copy account tooltips & pre-rendered numbered accounts ---
  'Kopier kontonummer 6810': 'Copy account number 6810',
  '6810 Datakostnad og programvare': '6810 IT and software expenses',
  'Kopier kontonummer 7360': 'Copy account number 7360',
  '7360 Representasjon, ikke fradragsberettiget':
    '7360 Client entertainment (representasjon), non-deductible',
  'Kopier kontonummer 5910': 'Copy account number 5910',
  '5910 Kantinekostnad og overtidsmat': '5910 Canteen costs and overtime meals',
  'Kopier kontonummer 6500': 'Copy account number 6500',
  '6500 Verktøy og inventar': '6500 Tools, fixtures, and equipment',
  'Kopier kontonummer 1250': 'Copy account number 1250',
  '1250 Inventar og utstyr': '1250 Furniture, fixtures, and equipment',
  'Kopier kontonummer 6900': 'Copy account number 6900',
  '6900 Telefon og internett': '6900 Phone and internet',

  // --- APP_PATH_LABELS (with and without trailing arrow) ---
  'Før under Bokfør': 'Record under Post',
  'Før under Bokfør →': 'Record under Post →',
  'Gå til Faktura': 'Go to Invoices',
  'Gå til Faktura →': 'Go to Invoices →',
  'Gå til Tilbud og ordre': 'Go to Quotes and orders',
  'Gå til Tilbud og ordre →': 'Go to Quotes and orders →',
  'Gå til Produktregister': 'Go to Products',
  'Gå til Produktregister →': 'Go to Products →',
  'Gå til Timer og prosjekter': 'Go to Time and projects',
  'Gå til Timer og prosjekter →': 'Go to Time and projects →',
  'Før leverandørfaktura': 'Record supplier invoice',
  'Før leverandørfaktura →': 'Record supplier invoice →',
  'Gå til Innboks': 'Go to Inbox',
  'Gå til Innboks →': 'Go to Inbox →',
  'Gå til Bankavstemming': 'Go to Bank reconciliation',
  'Gå til Bankavstemming →': 'Go to Bank reconciliation →',
  'Før under Reise og kjørebok': 'Record under Travel and mileage log',
  'Før under Reise og kjørebok →': 'Record under Travel and mileage log →',
  'Gå til Lønn': 'Go to Payroll',
  'Gå til Lønn →': 'Go to Payroll →',
  'Gå til A-melding': 'Go to A-melding',
  'Gå til A-melding →': 'Go to A-melding →',
  'Gå til Mva-melding': 'Go to VAT return',
  'Gå til Mva-melding →': 'Go to VAT return →',
  'Gå til Mva-justeringer': 'Go to VAT adjustments',
  'Gå til Mva-justeringer →': 'Go to VAT adjustments →',
  'Se i Regnskap': 'View in Financial reports',
  'Se i Regnskap →': 'View in Financial reports →',
  'Gå til Budsjett': 'Go to Budget',
  'Gå til Budsjett →': 'Go to Budget →',
  'Gå til Analyse': 'Go to Analysis',
  'Gå til Analyse →': 'Go to Analysis →',
  'Opprett periodisering': 'Create accrual schedule',
  'Opprett periodisering →': 'Create accrual schedule →',
  'Gå til Periodelås': 'Go to Period lock',
  'Gå til Periodelås →': 'Go to Period lock →',
  'Registrer under Anlegg': 'Register under Fixed assets',
  'Registrer under Anlegg →': 'Register under Fixed assets →',
  'Gå til Årsavslutning': 'Go to Year-end closing',
  'Gå til Årsavslutning →': 'Go to Year-end closing →',
  'Gå til Skattemelding': 'Go to Tax return',
  'Gå til Skattemelding →': 'Go to Tax return →',
  'Gå til Verdipapirer og formue': 'Go to Securities and wealth',
  'Gå til Verdipapirer og formue →': 'Go to Securities and wealth →',
  'Gå til Aksjonærregister': 'Go to Shareholder register',
  'Gå til Aksjonærregister →': 'Go to Shareholder register →',
  'Gå til Årsregnskap': 'Go to Annual accounts',
  'Gå til Årsregnskap →': 'Go to Annual accounts →',
  'Åpne Kontoplan': 'Open Chart of accounts',
  'Åpne Kontoplan →': 'Open Chart of accounts →',
  'Gå til Avdelinger': 'Go to Departments and projects',
  'Gå til Avdelinger →': 'Go to Departments and projects →',
  'Gå til Parter': 'Go to Customers and suppliers',
  'Gå til Parter →': 'Go to Customers and suppliers →',
  'Se Frister': 'View Deadlines',
  'Se Frister →': 'View Deadlines →',
  'Se Meldinger og krav': 'View Messages and tax claims',
  'Se Meldinger og krav →': 'View Messages and tax claims →',
  'Gå til SAF-T': 'Go to SAF-T',
  'Gå til SAF-T →': 'Go to SAF-T →',
  'Gå til Klientoversikt': 'Go to Client overview',
  'Gå til Klientoversikt →': 'Go to Client overview →',
  'Gå til Webhooks': 'Go to Webhooks',
  'Gå til Webhooks →': 'Go to Webhooks →',
  'Se Bilag': 'View Vouchers',
  'Se Bilag →': 'View Vouchers →',
  'Gå til Inngående balanse': 'Go to Opening balance',
  'Gå til Inngående balanse →': 'Go to Opening balance →',
  'Før manuelt bilag': 'Post manual journal entry',
  'Før manuelt bilag →': 'Post manual journal entry →',
  'Se Likviditetsprognose →': 'View Cash flow forecast →',
  'Gå til Oppgjør og Z-rapport': 'Go to Settlements and Z-reports',
  'Gå til Oppgjør og Z-rapport →': 'Go to Settlements and Z-reports →',
  'Gå til Lån og utbytte': 'Go to Loans and dividends',
  'Gå til Lån og utbytte →': 'Go to Loans and dividends →',
  'Gå til Attestering': 'Go to Purchase approvals',
  'Gå til Attestering →': 'Go to Purchase approvals →',
  'Gå til Avstemming': 'Go to Reconciliation',
  'Gå til Avstemming →': 'Go to Reconciliation →',
  'Åpne Kontohjelp': 'Open Account Help',
  'Åpne Kontohjelp →': 'Open Account Help →',

  // --- Offline fallback scenarios (pre-rendered statically on /kontohjelp/) ---
  'Fjernleverbare tjenester fra utlandet faktureres uten norsk mva. Mva-registrerte bedrifter fører på 6810 med omvendt avgiftsplikt (kode 86 ved fradragsrett, kode 87 uten).':
    'Remotely deliverable services from abroad are invoiced without Norwegian VAT. VAT-registered businesses post to account 6810 with reverse-charge VAT (code 86 if deductible, code 87 if non-deductible).',
  'Omvendt avgiftsplikt 25 %: kode 86 (med fradragsrett) eller kode 87 (uten).':
    'Reverse-charge VAT 25%: code 86 (with right to deduct) or code 87 (without right to deduct).',
  'Merverdiavgiftsloven § 3-30 og § 11-3': 'VAT Act (Merverdiavgiftsloven) §§ 3-30 and 11-3',
  'Fjernleverbare konsulent- og frilanstjenester fra utlandet (f.eks. Storbritannia, EU eller USA) registreres i fakturavalutaen på /leverandorfaktura/ med 6700 og omvendt avgiftsplikt (kode 86 eller 87). Betales med PSD2-utenlandsbetaling, pain.001 eller nettbank med automatisk valutadifferanse på 8060/8160.':
    'Remotely delivered consulting and freelance services from abroad (e.g. UK, EU, or US) are registered in the invoice currency on /leverandorfaktura/ under 6700 with reverse-charge VAT (code 86 or 87). Pay via PSD2 cross-border FX, pain.001, or online bank with automatic FX gain/loss on 8060/8160.',
  'Omvendt avgiftsplikt 25 %: kode 86 (med fradragsrett, netto 0 kr) eller kode 87 (uten fradragsrett, eller ikke mva-registrert over 2 000 kr i kvartalet).':
    'Reverse-charge VAT 25%: code 86 (with right to deduct, NOK 0 net) or code 87 (without right to deduct, or non-VAT-registered over NOK 2,000 per quarter).',
  'Merverdiavgiftsloven § 3-30, § 11-3 og § 15-6, skatteloven § 6-1':
    'VAT Act (Merverdiavgiftsloven) §§ 3-30, 11-3, and 15-6, Tax Act (Skatteloven) § 6-1',
  'Salg til kunder utenfor Norge føres normalt på 3120 med 0 % eksport-mva (kode 52). På /faktura/ kan du utstede faktura på engelsk og i GBP, EUR eller USD med kurs fra Norges Bank, IBAN/BIC og automatisk 8060/8160 ved innbetaling.':
    'Sales to customers outside Norway are normally booked to 3120 with 0% export VAT (code 52). On /faktura/ you can issue invoices in English and in GBP, EUR, or USD with Norges Bank exchange rates, IBAN/BIC, and automatic 8060/8160 FX settlement on payment.',
  'Avgiftsfri utførsel (0 % mva): bruk kode 52 (mval. § 6-21 / § 6-22).':
    'Zero-rated export (0% VAT): use code 52 (VAT Act §§ 6-21 / 6-22).',
  'Merverdiavgiftsloven § 6-21 og § 6-22, bokføringsforskriften § 5-1-1 nr. 6':
    'VAT Act (Merverdiavgiftsloven) §§ 6-21 and 6-22, Bookkeeping Regulations § 5-1-1(6)',
  'Mat og drikke for kunder og forretningsforbindelser er normalt ikke fradragsberettiget og gir aldri mva-fradrag. Før på 7360 med mva-kode 0 og noter deltakere og formål.':
    'Food and drink for clients and business contacts (representasjon) is normally non-deductible for tax and never qualifies for VAT deduction. Post to 7360 with VAT code 0 and record attendees and purpose.',
  'Ingen mva-fradrag (kode 0).': 'No VAT deduction (code 0).',
  'Skatteloven § 6-21, mval. § 8-3': 'Tax Act (Skatteloven) § 6-21, VAT Act (mval.) § 8-3',
  'Skattefri opptil 200 kr ved sammenhengende fravær minst 10 timer. Føres på 5910 (eller 7790). Ingen mva-fradrag.':
    'Tax-free up to NOK 200 when continuously away from home for at least 10 hours. Post to 5910 (or 7790). No VAT deduction.',
  'FSFIN § 5-15-5, mval. § 8-3 bokstav d':
    'Tax Regulations (FSFIN) § 5-15-5, VAT Act (mval.) § 8-3(d)',
  'Utstyr under 30 000 kr (ekskl. fradragsberettiget mva) eller med levetid under 3 år kostnadsføres direkte på 6500 eller 6551.':
    'Equipment costing under NOK 30,000 (excl. deductible VAT) or with a useful life under 3 years is expensed directly to 6500 or 6551.',
  '25 % inngående mva (kode 1).': '25% input VAT (code 1).',
  'Skatteloven § 14-40': 'Tax Act (Skatteloven) § 14-40',
  'Kjøp fra 30 000 kr med levetid minst 3 år aktiveres på balansen (1280 for PC saldogruppe a, 1250 for inventar saldogruppe d) og registreres under /anlegg/.':
    'Purchases of NOK 30,000 or more with a useful life of at least 3 years are capitalised on the balance sheet (1280 for PCs in depreciation group a, 1250 for equipment in depreciation group d) and registered under /anlegg/.',
  '25 % inngående mva (kode 1) fradragsføres ved kjøp.':
    '25% input VAT (code 1) is deducted upon purchase.',
  'Skatteloven § 14-40 og § 14-43': 'Tax Act (Skatteloven) §§ 14-40 and 14-43',
  'Føres på 6900. Ved privat bruk av bedriftsbetalt mobil/bredbånd gjelder ekom-sjablongen (4 392 kr/år) og mva-fradrag kun på næringsdelen.':
    'Post to 6900. If company-paid mobile/broadband is also used privately, the electronic communications standard benefit applies (NOK 4,392/year, ekom rule) and VAT is only deductible on the business share.',
  '25 % inngående mva (kode 1) på næringsdelen.': '25% input VAT (code 1) on the business share.',
  'FSFIN § 5-12-20, mval. § 8-1 og § 8-2':
    'Tax Regulations (FSFIN) § 5-12-20, VAT Act (mval.) §§ 8-1 and 8-2',
  'Månedsgebyr, kortinnløsning og transaksjonsgebyrer føres på 7770 uten mva.':
    'Monthly banking fees, card acquiring, and transaction fees are posted to 7770 without VAT.',
  'Ingen merverdiavgift (kode 0).': 'No VAT (code 0).',
  'Merverdiavgiftsloven § 3-6': 'VAT Act (Merverdiavgiftsloven) § 3-6',
  'Standardfradrag på 2 250 kr eller faktiske utgifter etter areal for eget kontorrom. Føres på 6300 mot 2060 uten mva.':
    'Standard deduction of NOK 2,250 or actual expenses allocated by floor area for a dedicated home office room. Post to 6300 against 2060 without VAT.',
  'Mva-oppgjør (betale eller få tilbake mva)': 'VAT settlement (paying or receiving a VAT refund)',
  'Betaling eller utbetaling av levert mva-melding føres mot 2740 Oppgjørskonto merverdiavgift med kode 0.':
    'Payment or refund of a submitted VAT return is posted against 2740 VAT settlement account with code 0.',
  'NS 4102 konto 2740': 'NS 4102 account 2740',

  // --- Offline fallback glossary (pre-rendered statically on /kontohjelp/) ---
  'De to sidene i dobbel bokføring. Eiendeler og kostnader øker på debet; inntekter, gjeld og egenkapital øker på kredit.':
    'The two sides of double-entry bookkeeping. Assets and expenses increase on debit; revenue, liabilities, and equity increase on credit.',
  '1 000 kr husleie betalt fra bank: debet 6300, kredit 1920.':
    'NOK 1,000 rent paid from bank: debit 6300, credit 1920.',
  'Omvendt avgiftsplikt (snudd avregning)': 'Reverse-charge VAT (omvendt avgiftsplikt)',
  'Kjøperen beregner og rapporterer mva selv ved kjøp av fjernleverbare tjenester fra utlandet (kode 86/87) og ved vareimport (kode 81/83).':
    'The buyer self-assesses and reports VAT on remotely deliverable services purchased from abroad (code 86/87) and on imported goods (code 81/83).',
  'En SaaS-faktura fra utlandet på 1 000 kr føres med kode 86 slik at utgående og inngående mva går i null.':
    'A foreign SaaS invoice of NOK 1,000 is posted with code 86 so output and input VAT cancel each other out.',
  'Å fordele en kostnad eller inntekt over de månedene den faktisk gjelder, ved hjelp av balansekonto 1700 eller 2970.':
    'Spreading an expense or revenue across the months it actually covers, using balance-sheet account 1700 (prepaid expenses) or 2970 (deferred revenue).',
  'En årsforsikring på 12 000 kr fordeles med 1 000 kr per måned på /periodisering/.':
    'An annual insurance policy of NOK 12,000 is spread at NOK 1,000 per month on /periodisering/.',

  // --- Help articles section header, filters, counts & buttons ---
  '← Tilbake til hjelpeartikler': '← Back to help articles',
  'Åpne som ren Markdown': 'Open as plain Markdown',
  'Steg-for-steg-guider for hver side i Myntos (': 'Step-by-step guides for every page in Myntos (',
  'artikler på engelsk, laget for både deg og KI-assistenter).':
    'articles in English, written for both you and AI assistants).',
  'Filtrer hjelpeartikler etter tema': 'Filter help articles by topic',
  'Søk i hjelpeartikler': 'Search help articles',
  'Filtrer artikler …': 'Filter articles …',
  'Ingen hjelpeartikler matchet søket.': 'No help articles matched your search.',

  // --- Bottom NS 4102 structure guide & disclaimer ---
  'Slik er norsk kontoplan (NS 4102) bygget opp':
    'How the Norwegian chart of accounts (NS 4102) is structured',
  'Alle kontoer i norsk regnskap har fire siffer. Det første sifferet forteller deg om kontoen hører til balansen (klasse 1 og 2) eller resultatregnskapet (klasse 3 til 8).':
    'All accounts in Norwegian accounting have four digits. The first digit tells you whether the account belongs to the balance sheet (classes 1 and 2) or the income statement (classes 3 to 8).',
  'Klasse 1: Eiendeler': 'Class 1: Assets',
  'Bank (1920), kundefordringer (1500), driftsmidler (1250/1280), forskudd (1700)':
    'Bank (1920), accounts receivable (1500), fixed assets (1250/1280), prepaid expenses (1700)',
  'Klasse 2: Egenkapital og gjeld': 'Class 2: Equity and liabilities',
  'Aksjekapital (2000), privatkonto (2060), lån (2220), leverandørgjeld (2400), mva (2700–2740)':
    "Share capital (2000), owner's account (2060), loans (2220), accounts payable (2400), VAT (2700–2740)",
  'Klasse 3: Salgsinntekter': 'Class 3: Sales revenue',
  'Klasse 3: Salgs- og driftsinntekter': 'Class 3: Sales and operating revenue',
  'Salg 25 % (3000), 15 % (3010), 12 % (3020), avgiftsfritt (3100), eksport (3120), unntatt mva (3200)':
    'Sales 25% VAT (3000), 15% (3010), 12% (3020), zero-rated (3100), exports (3120), VAT-exempt (3200)',
  'Klasse 4: Varekostnad': 'Class 4: Cost of goods sold',
  'Varekjøp for videresalg og innsatsvarer i produksjon (4000)':
    'Goods purchased for resale and production inputs (4000)',
  'Klasse 5: Lønnskostnad': 'Class 5: Payroll expenses',
  'Fastlønn (5000), feriepenger (5020), AGA (5400), overtidsmat (5910), OTP (5940)':
    "Salaries (5000), holiday pay (5020), employer's NIC / AGA (5400), overtime meals (5910), occupational pension / OTP (5940)",
  'Klasse 6: Annen driftskostnad': 'Class 6: Other operating expenses',
  'Avskrivning (6000), husleie (6300), strøm (6340), utstyr (6500), IT/programvare (6810)':
    'Depreciation (6000), rent (6300), electricity (6340), equipment (6500), IT/software (6810)',
  'Klasse 7: Annen driftskostnad': 'Class 7: Other operating expenses',
  'Bil (7000/7080), reise/diett (7100–7160), markedsføring (7320), representasjon (7360), bankgebyr (7770)':
    'Vehicle (7000/7080), travel/per diem (7100–7160), marketing (7320), client entertainment (7360), bank fees (7770)',
  'Klasse 8: Finans og skatt': 'Class 8: Finance and tax',
  'Klasse 8: Finans, skatt og resultatdisponering': 'Class 8: Finance, tax, and profit allocation',
  'Renteinntekt (8050), valuta (8060/8160), rentekostnad (8150), skatt (8300), utbytte (8920)':
    'Interest income (8050), FX gains/losses (8060/8160), interest expense (8150), income tax (8300), dividends (8920)',
  'Kontohjelp gir praktisk veiledning etter NS 4102, skatteloven og merverdiavgiftsloven, men erstatter ikke statsautorisert regnskapsfører i komplekse saker. Trykk':
    'Account Help provides practical guidance under NS 4102, the Norwegian Tax Act (skatteloven), and the VAT Act (merverdiavgiftsloven), but does not replace a state-authorised accountant in complex matters. Click',
  '? Hjelp': '? Help',
  'eller tasten': 'or press the',
  'fra hvilken som helst side i Myntos for sidehjelp.': 'key from any page in Myntos for page help.',

  // --- All 63 backend Kontohjelp booking scenarios (catalogue.py) ---
  'Telefon og mobilabonnement': 'Phone and mobile subscriptions',
  'Løpende mobil- og telefonabonnement føres på konto 6900. Når bedriften dekker mobil for ansatt (eller eier i AS/ENK) som også brukes privat, skal det fordelsbeskattes med sjablongtillegget på 4 392 kr i året (ekom-regelen), og du kan bare kreve mva-fradrag for den delen som knytter seg til næringsbruken.':
    'Ongoing mobile and phone subscriptions are posted to account 6900. When the company pays for a mobile phone for an employee (or owner in an AS/ENK) that is also used privately, it is taxed as a benefit-in-kind using the flat NOK 4,392/year standard addition (ekom rule), and you may only deduct VAT on the business-use share.',
  '25 % inngående mva (kode 1) på næringsandelen. Ingen fradrag for privat andel (kode 0).':
    '25% input VAT (code 1) on the business share. No deduction on the private share (code 0).',
  'Skatteloven § 5-12, FSFIN § 5-12-20, mval. § 8-1 og § 8-2':
    'Tax Act (Skatteloven) § 5-12, FSFIN § 5-12-20, VAT Act (mval.) §§ 8-1 and 8-2',

  'Internett og bredbånd': 'Internet and broadband',
  'Bredbånd til kontorlokaler føres på 6900 med fullt fradrag. Dekker bedriften bredbånd hjemme hos ansatt eller eier, inngår det i samme sjablongregel for elektronisk kommunikasjon (maks 4 392 kr i skattepliktig fordel totalt per år for mobil og bredbånd samlet).':
    'Broadband for business premises is posted to 6900 with full deduction. If the company covers home broadband for an employee or owner, it falls under the same standard electronic-communications benefit rule (maximum NOK 4,392 taxable benefit per year in total for mobile and broadband combined).',
  '25 % inngående mva (kode 1) på næringsdelen. Ingen fradrag for privat bruk (kode 0).':
    '25% input VAT (code 1) on the business share. No deduction for private use (code 0).',

  'Hjemmekontor i enkeltpersonforetak (ENK)': 'Home office in a sole proprietorship (ENK)',
  'I ENK kan du kreve fradrag for eget rom i boligen som utelukkende brukes til næringsvirksomhet. Du velger hvert år mellom standardfradraget på 2 240 kr per år (2026-sats) eller faktiske, dokumenterte utgifter (strøm, forsikring, kommunale avgifter) fordelt etter areal. Føres vanligvis ved årsslutt mot privatkonto 2060 via manuelt bilag.':
    'In an ENK you may deduct a dedicated room in your home used exclusively for business. Each year you choose between the standard deduction of NOK 2,240 per year (2026 rate) or actual documented costs (electricity, insurance, municipal fees) allocated by floor area. Usually posted at year-end against 2060 via a manual journal entry.',
  'Ingen merverdiavgift (kode 0). Privat bolig er utenfor mva-området.':
    'No VAT (code 0). A private residence is outside the scope of VAT.',
  'Skatteloven § 6-1, FSFIN § 6-1-3': 'Tax Act (Skatteloven) § 6-1, FSFIN § 6-1-3',
  'Skatteloven § 6-1, FSFIN § 6-13-2': 'Tax Act (Skatteloven) § 6-1, FSFIN § 6-13-2',

  'Hjemmekontor i aksjeselskap (AS)': 'Home office in a limited company (AS)',
  'Et AS kan leie eget kontorrom hjemme hos eier eller ansatt når det foreligger en skriftlig leieavtale, reelt behov og markedsleie. Leieinntekten er skattefri for utleier når vilkårene for skattefri utleie av egen bolig er oppfylt, men vær oppmerksom på reglene om utleie til eget selskap og mulig skatteplikt ved utleie til arbeidsgiver utenfor vanlig boligutleie.':
    'An AS may rent a dedicated office room in the home of an owner or employee provided there is a written lease, genuine business need, and market rent. The rental income is tax-free for the landlord when the conditions for tax-free letting of a private home are met, but watch out for the rules on letting to your own company or employer outside ordinary residential letting.',
  'Ingen merverdiavgift (kode 0). Privat boligutleie er unntatt mva.':
    'No VAT (code 0). Residential property rental is exempt from VAT.',
  'Skatteloven § 6-1 og § 7-2, mval. § 3-11':
    'Tax Act (Skatteloven) §§ 6-1 and 7-2, VAT Act (mval.) § 3-11',

  'Programvare, lisenser og SaaS fra norsk leverandør':
    'Software, licences, and SaaS from a Norwegian supplier',
  'Løpende programvareabonnementer, skytjenester og lisenser kjøpt fra en norsk leverandør med norsk mva på fakturaen føres på 6810 Datakostnad og programvare. Betaler du for et helt år på forskudd og beløpet er vesentlig, bør du periodisere kostnaden over månedene på /periodisering/.':
    'Ongoing software subscriptions, cloud services, and licences bought from a Norwegian supplier with Norwegian VAT on the invoice are posted to 6810 IT and software expenses. If you prepay a full year and the amount is material, accrue the expense across the months on /periodisering/.',
  '25 % inngående mva (kode 1) når norsk mva står på fakturaen.':
    '25% input VAT (code 1) when Norwegian VAT is charged on the invoice.',
  'Skatteloven § 6-1, mval. § 8-1': 'Tax Act (Skatteloven) § 6-1, VAT Act (mval.) § 8-1',

  'Programvare og skytjenester fra utlandet (SaaS)':
    'Software and cloud services from abroad (SaaS)',
  'Når du kjøper fjernleverbare tjenester (programvare, skytjenester, KI-verktøy, lisenser) fra en leverandør utenfor Norge, faktureres det uten norsk mva. Som mva-registrert bedrift skal du beregne 25 % mva selv med omvendt avgiftsplikt (kode 86 ved fradragsrett, kode 87 uten fradragsrett). Da blir både utgående og inngående mva innberettet i mva-meldingen, og nettobeløpet blir 0 kr når du har full fradragsrett.':
    'When you buy remotely deliverable services (software, cloud services, AI tools, licences) from a supplier outside Norway, they are invoiced without Norwegian VAT. As a VAT-registered business you must self-assess 25% reverse-charge VAT (code 86 if deductible, code 87 if non-deductible). Both output and input VAT are reported on the VAT return, netting to NOK 0 when you have full deduction rights.',
  'Omvendt avgiftsplikt 25 %: bruk kode 86 (med fradragsrett) eller kode 87 (uten fradragsrett). Ikke mva-registrert bedrift med kjøp over 2 000 kr i kvartalet må levere egen omvendt mva-melding.':
    'Reverse-charge VAT 25%: use code 86 (with right to deduct) or code 87 (without right to deduct). Non-VAT-registered businesses with purchases over NOK 2,000 per quarter must file a separate reverse-charge VAT return.',
  'Merverdiavgiftsloven § 3-30, § 11-3 og § 15-6':
    'VAT Act (Merverdiavgiftsloven) §§ 3-30, 11-3, and 15-6',
  'Kjøper selskapet fjernleverbare konsulent-, IT-, design- eller frilanstjenester fra en leverandør i utlandet (for eksempel Storbritannia, EU eller USA), faktureres det uten norsk mva. Registrer leverandørfakturaen i fakturavalutaen (GBP, EUR, USD mfl.) på /leverandorfaktura/ (Norges Bank-kurs hentes automatisk), før på 6700 (eller 6810/7320) og bruk omvendt avgiftsplikt (kode 86 med fradragsrett, kode 87 uten). Betal fra Norge via direkte PSD2-utenlandsbetaling (IBAN og BIC/SWIFT), pain.001 på /betalinger/ eller nettbanken; eventuell valutadifferanse føres automatisk på 8060 eller 8160. Utføres fysisk arbeid i Norge av utenlandsk oppdragstaker, må oppdraget også vurderes for RF-1199 hos Skatteetaten.':
    'When your company buys remotely delivered consulting, IT, design, or freelance services from a supplier abroad (for example the UK, EU, or US), the bill is invoiced without Norwegian VAT. Register the supplier invoice in its billing currency (GBP, EUR, USD, etc.) on /leverandorfaktura/ (Norges Bank exchange rate is fetched automatically), post to 6700 (or 6810/7320), and apply reverse-charge VAT (code 86 with deduction, code 87 without). Pay from Norway via direct PSD2 cross-border FX (IBAN and BIC/SWIFT), pain.001 on /betalinger/, or your online bank; any FX difference posts automatically to 8060 or 8160. If a foreign contractor performs physical work in Norway, also check RF-1199 reporting with Skatteetaten.',
  'Omvendt avgiftsplikt 25 %: kode 86 (med fradragsrett, netto 0 kr) eller kode 87 (uten fradragsrett, eller ikke mva-registrert ved kjøp over 2 000 kr i kvartalet).':
    'Reverse-charge VAT 25%: code 86 (with right to deduct, NOK 0 net) or code 87 (without right to deduct, or non-VAT-registered on purchases over NOK 2,000 per quarter).',
  'Salg av varer og fjernleverbare tjenester til kunder utenfor Norge (for eksempel Storbritannia, EU eller USA) er normalt avgiftsfri utførsel på konto 3120 med mva-kode 52 (0 % mva). På /faktura/ kan du velge engelsk PDF og e-post, fakturere i GBP, EUR, USD eller annen valuta med automatisk kurs fra Norges Bank, og vise selskapets IBAN og BIC/SWIFT. Valutadifferanse ved innbetaling føres automatisk på 8060 eller 8160, og årsavslutningens valutavurdering (§ 5-9) finnes på /leverandorfaktura/. Merk at Myntos fører regnskap for norske selskaper (NS 4102 og NOK), ikke utenlandskregistrerte selskaper.':
    'Sales of goods and remotely delivered services to customers outside Norway (for example the UK, EU, or US) are normally zero-rated exports on account 3120 with VAT code 52 (0% VAT). On /faktura/ you can choose English PDF and email, invoice in GBP, EUR, USD, or another currency with automatic Norges Bank exchange rates, and display your company IBAN and BIC/SWIFT. Realized FX differences on payment post automatically to 8060 or 8160, and year-end FX revaluation (§ 5-9) is available on /leverandorfaktura/. Note that Myntos keeps accounts for Norwegian companies (NS 4102 and NOK), not foreign-registered entities.',
  'Avgiftsfri utførsel (0 % mva): bruk kode 52 (mval. § 6-21 / § 6-22). Faktura i utenlandsk valuta viser lovpålagt mva-omregning i NOK (§ 5-1-1 nr. 6).':
    'Zero-rated export (0% VAT): use code 52 (VAT Act §§ 6-21 / 6-22). Foreign-currency invoices include the statutory NOK VAT restatement (Bookkeeping Regulations § 5-1-1(6)).',

  'Domene, webhotell og e-posttjenester': 'Domain names, web hosting, and email services',
  'Domeneavgifter, webhotell, DNS og e-posttjenester er løpende IT-kostnader på konto 6810. Sjekk om leverandøren er norsk (med norsk mva på fakturaen) eller utenlandsk (omvendt avgiftsplikt kode 86).':
    'Domain fees, web hosting, DNS, and email services are recurring IT expenses on account 6810. Check whether the supplier is Norwegian (Norwegian VAT on the invoice) or foreign (reverse-charge VAT code 86).',
  '25 % inngående mva (kode 1) fra norsk leverandør. Kode 86 ved kjøp fra utlandet.':
    '25% input VAT (code 1) from a Norwegian supplier. Code 86 when bought from abroad.',
  'Skatteloven § 6-1, mval. § 3-30 og § 8-1':
    'Tax Act (Skatteloven) § 6-1, VAT Act (mval.) §§ 3-30 and 8-1',

  'PC, mobil og utstyr under 30 000 kr': 'PC, mobile phone, and equipment under NOK 30,000',
  'PC, mobil, verktøy og utstyr under 30 000 kr':
    'PC, mobile phone, tools, and equipment under NOK 30,000',
  'Verktøy, utstyr og datautstyr som koster under 30 000 kr (ekskl. mva hvis du har mva-fradrag, inkl. mva hvis du ikke har fradrag), eller har kortere levetid enn 3 år, kan kostnadsføres direkte i kjøpsåret. Bruk 6500 Verktøy og inventar eller 6551 Datautstyr.':
    'Tools, equipment, and IT hardware costing under NOK 30,000 (excl. VAT if you can deduct VAT, incl. VAT otherwise), or with a useful life shorter than 3 years, can be expensed directly in the year of purchase. Use 6500 Tools, fixtures, and equipment or 6551 IT equipment.',
  '25 % inngående mva (kode 1) for avgiftspliktig virksomhet.':
    '25% input VAT (code 1) for VAT-liable businesses.',
  'Skatteloven § 14-40 (beløpsgrense 30 000 kr fra inntektsåret 2024)':
    'Tax Act (Skatteloven) § 14-40 (NOK 30,000 threshold from income year 2024)',

  'PC, maskiner og utstyr fra 30 000 kr (aktivering)':
    'PC, machinery, and equipment from NOK 30,000 (capitalisation)',
  'Kjøp fra 30 000 kr (ekskl. fradragsberettiget mva) som skal brukes i virksomheten i minst 3 år, skal aktiveres på balansen i stedet for å føres som kostnad med en gang. Kontormaskiner og PC føres på 1280 (saldogruppe a, 30 % avskrivning), mens annet inventar og maskiner føres på 1250 (saldogruppe d, 20 % avskrivning). Registrer eiendelen på /anlegg/ slik at årsavskrivningen beregnes automatisk.':
    'Purchases of NOK 30,000 or more (excl. deductible VAT) intended for business use for at least 3 years must be capitalised on the balance sheet rather than expensed immediately. Office machines and PCs go to 1280 (depreciation group a, 30% declining balance), while other fixtures and machinery go to 1250 (depreciation group d, 20%). Register the asset on /anlegg/ for automatic annual depreciation.',
  '25 % inngående mva (kode 1) trekkes fra med en gang i kjøpsterminen.':
    '25% input VAT (code 1) is deducted immediately in the VAT period of purchase.',
  'Skatteloven § 14-40 og § 14-43 (saldogruppe a og d)':
    'Tax Act (Skatteloven) §§ 14-40 and 14-43 (depreciation groups a and d)',

  'Kontorrekvisita og forbruksmateriell': 'Office supplies and consumables',
  'Forbruksmateriell til kontoret som papir, penner, blekkpatroner, kabler og små rekvisita føres på 6800 Kontorrekvisita.':
    'Office consumables such as paper, pens, ink cartridges, cables, and small supplies are posted to 6800 Office supplies.',

  'Husleie og kontorleie med mva': 'Office and premises rent with VAT',
  'Leie av kontor, verksted, lager eller coworking-plass føres på 6300 Leie av lokaler. Når utleier er frivillig registrert for utleie av næringseiendom, står det 25 % mva på fakturaen og du har fradragsrett hvis du driver mva-pliktig virksomhet.':
    'Rent for an office, workshop, warehouse, or coworking space is posted to 6300 Rent of premises. When the landlord is voluntarily VAT-registered for commercial letting, 25% VAT appears on the invoice and is deductible if your business is VAT-liable.',
  '25 % inngående mva (kode 1) når mva er spesifisert på husleiefakturaen.':
    '25% input VAT (code 1) when VAT is specified on the rent invoice.',
  'Merverdiavgiftsloven § 2-3 og § 8-1': 'VAT Act (Merverdiavgiftsloven) §§ 2-3 and 8-1',

  'Husleie og kontorleie uten mva': 'Office and premises rent without VAT',
  'Utleie av fast eiendom er som hovedregel unntatt fra mva. Står det ikke mva på husleiefakturaen, fører du hele beløpet på 6300 med mva-kode 0 (ingen mva). Du skal aldri beregne eller trekke fra mva som utleier ikke har fakturert.':
    'Letting of real property is generally exempt from VAT. If there is no VAT on the rent invoice, post the full amount to 6300 with VAT code 0 (no VAT). Never calculate or deduct VAT that the landlord has not invoiced.',
  'Ingen merverdiavgift (kode 0) når utleier ikke er frivillig registrert.':
    'No VAT (code 0) when the landlord is not voluntarily VAT-registered.',
  'Merverdiavgiftsloven § 3-11 første ledd': 'VAT Act (Merverdiavgiftsloven) § 3-11(1)',

  'Strøm, nettleie og oppvarming': 'Electricity, grid fees, and heating',
  'Strøm, nettleie og fjernvarme til næringslokaler føres på 6340 Lys, varme og strøm. Gjelder det hjemmekontor i privat bolig, følger det reglene for hjemmekontor i stedet.':
    'Electricity, grid fees, and district heating for business premises are posted to 6340 Electricity, heating, and utilities. For a home office in a private residence, follow the home office rules instead.',
  '25 % inngående mva (kode 1). Merk at Nordland, Troms og Finnmark har fritak (0 %).':
    '25% input VAT (code 1). Note that Nordland, Troms, and Finnmark have a zero-rate exemption (0%).',
  'Skatteloven § 6-1, mval. § 6-6 og § 8-1':
    'Tax Act (Skatteloven) § 6-1, VAT Act (mval.) §§ 6-6 and 8-1',

  'Renhold, renovasjon og vedlikehold av lokaler':
    'Cleaning, waste collection, and premises maintenance',
  'Løpende renhold, renovasjon og vann/avløp til næringslokaler føres på 6390 (eller 6300). Reparasjon og vedlikehold som holder lokalet i opprinnelig stand føres på 6600. Påkostninger som øker standarden utover opprinnelig stand må aktiveres.':
    'Ongoing cleaning, waste collection, and water/sewage for business premises are posted to 6390 (or 6300). Repairs and maintenance that preserve the original condition go to 6600. Upgrades that raise the standard beyond original condition must be capitalised.',
  '25 % inngående mva (kode 1) på renhold og vedlikehold. 15 % (kode 11) på vann og avløp.':
    '25% input VAT (code 1) on cleaning and maintenance. 15% (code 11) on water and sewage.',
  'Skatteloven § 6-11, mval. § 5-16 og § 8-1':
    'Tax Act (Skatteloven) § 6-11, VAT Act (mval.) §§ 5-16 and 8-1',

  'Representasjon, kundemiddag og forretningslunsj':
    'Client entertainment (representasjon), client dinners, and business lunches',
  'Utgifter til mat og drikke for kunder, leverandører og forretningsforbindelser (representasjon) er som hovedregel IKKE skattemessig fradragsberettiget og gir ALDRI fradrag for mva (mval. § 8-3). Før på 7360 Representasjon, ikke fradragsberettiget. Kun beskjeden bevertning innenfor beløpsgrensen på 592 kr per person i 2026 og 608 kr per person i 2027 (FSFIN § 6-21-2, i forretningstiden eller i direkte tilknytning til forhandlinger, og helt uten brennevin; øl og vin i rimelig mengde kan inngå) gir skattefradrag på 7350. Grensen er absolutt: overstiges beløpsgrensen per person (592 kr i 2026 / 608 kr i 2027) eller serveres det brennevin, faller skattefradraget bort for hele beløpet. Noter alltid navn på deltakere, bedrift og formål på kvitteringen (bokføringsforskriften § 5-11).':
    'Food and drink for clients, suppliers, and business contacts (representasjon) is generally NOT tax-deductible and NEVER qualifies for VAT deduction (VAT Act § 8-3). Post to 7360 Client entertainment, non-deductible. Only modest hospitality within the statutory limit of NOK 592 per person in 2026 and NOK 608 per person in 2027 (FSFIN § 6-21-2, during business hours or directly tied to negotiations, with no spirits; beer and wine in modest amounts may be included) is tax-deductible on 7350. The limit is strict: if the per-person limit (NOK 592 in 2026 / NOK 608 in 2027) is exceeded or spirits are served, the tax deduction is disallowed for the entire bill. Always note attendee names, company, and purpose on the receipt (Bookkeeping Regulations § 5-11).',
  'Ingen mva-fradrag (kode 0). Servering og representasjon er avskåret fra fradrag.':
    'No VAT deduction (code 0). Catering and client entertainment are excluded from VAT deduction.',
  'Skatteloven § 6-21, FSFIN § 6-21-2, bokføringsforskriften § 5-11, mval. § 8-3':
    'Tax Act (Skatteloven) § 6-21, FSFIN § 6-21-2, Bookkeeping Regulations § 5-11, VAT Act (mval.) § 8-3',

  'Overtidsmat til ansatte': 'Overtime meals for employees',
  'Arbeidsgiver kan dekke overtidsmat skattefritt opptil 200 kr per døgn (2026-sats) når den ansatte har sammenhengende fravær fra hjemmet på minst 10 timer (arbeidstid + reisevei). Føres på 5910 Kantinekostnad og overtidsmat (eller 7790). Det er ikke mva-fradrag på mat og servering til ansatte.':
    'Employers may cover overtime meals tax-free up to NOK 200 per day (2026 rate) when the employee is continuously away from home for at least 10 hours (work + commute). Post to 5910 Canteen costs and overtime meals (or 7790). There is no VAT deduction on meals and catering for employees.',
  'Ingen mva-fradrag (kode 0). Servering og kost til ansatte gir ikke fradrag.':
    'No VAT deduction (code 0). Catering and meals for employees are not deductible for VAT.',
  'FSFIN § 5-15-5, mval. § 8-3 første ledd bokstav d':
    'Tax Regulations (FSFIN) § 5-15-5, VAT Act (mval.) § 8-3(1)(d)',

  'Møtemat, kaffe, frukt og lunsj på kontoret':
    'Meeting food, coffee, fruit, and office lunches',
  'Kaffe, te, fruktordning og enkel mat til interne møter eller styremøter er en fradragsberettiget drifts- eller velferdskostnad for bedriften når det finnes ansatte. Før på 5910 (eller 6860 for møter / 7790). Merk at mva på mat, drikke og servering til ansatte og kontoret IKKE er fradragsberettiget, og i et ENK uten ansatte regnes vanlig lunsj som privat kostnad.':
    'Coffee, tea, fruit schemes, and simple food for internal or board meetings are deductible operating or welfare expenses when the business has employees. Post to 5910 (or 6860 for meetings / 7790). Note that VAT on food, drink, and catering for staff and the office is NOT deductible, and in an ENK without employees ordinary lunch is a private expense.',
  'Ingen mva-fradrag (kode 0). Kost og servering er unntatt fra mva-fradrag.':
    'No VAT deduction (code 0). Meals and catering are excluded from VAT deduction.',
  'Skatteloven § 6-1 og § 5-15, mval. § 8-3 første ledd bokstav d':
    'Tax Act (Skatteloven) §§ 6-1 and 5-15, VAT Act (mval.) § 8-3(1)(d)',

  'Gaver til ansatte (jul, bursdag, jubileum)':
    'Gifts to employees (Christmas, birthdays, anniversaries)',
  'Bedriften kan gi skattefrie alminnelige gaver til ansatte opptil 5 000 kr per år (2026, må være naturalytelse eller gavekort som ikke kan veksles inn i kontanter). I tillegg gjelder egne skattefrie satser for anlednings- og oppmerksomhetsgaver opptil 4 000 kr (bryllup, 50-, 60-, 70-, 75- eller 80-årsdag, pensjonering eller slutt etter minst 10 år, og bedriftens 25-årsjubileum mfl.) og opptil 8 000 kr ved lang tjenestetid (20 år i bedriften, og deretter hvert 10. år). Før på 5900 Gaver til ansatte. Ingen mva-fradrag på gaver.':
    'The company may give tax-free general gifts to employees up to NOK 5,000 per year (2026, must be non-cash items or non-redeemable gift cards). Separate tax-free limits apply for occasion and recognition gifts up to NOK 4,000 (wedding, 50th, 60th, 70th, 75th, or 80th birthday, retirement or leaving after at least 10 years, and the company 25th anniversary, etc.) and up to NOK 8,000 for long service (20 years with the company, and every 10 years thereafter). Post to 5900 Gifts to employees. No VAT deduction on gifts.',
  'Ingen mva-fradrag (kode 0). Gaver er avskåret fra mva-fradrag.':
    'No VAT deduction (code 0). Gifts are excluded from VAT deduction.',
  'FSFIN § 5-15-1, mval. § 8-3 første ledd bokstav f':
    'Tax Regulations (FSFIN) § 5-15-1, VAT Act (mval.) § 8-3(1)(f)',

  'Gaver og reklameartikler til kunder og samarbeidspartnere':
    'Gifts and promotional items for clients and partners',
  'Gaver til kunder er som hovedregel ikke fradragsberettiget (konto 7430, ingen mva-fradrag). Unntaket er enkle reklamegjenstander med firmalogo og bagatellmessig verdi (inntil 324 kr inkl. mva i 2026 og 333 kr inkl. mva i 2027 for skatt etter FSFIN § 6-21-5, og maks 100 kr inkl. mva for mva-fradrag på profilartikler etter mval. § 8-3). Slike reklameartikler føres på 7420 eller 7320.':
    'Gifts to clients are generally non-deductible (account 7430, no VAT deduction). The exception is simple promotional items bearing the company logo of trivial value (up to NOK 324 incl. VAT in 2026 and NOK 333 incl. VAT in 2027 for tax under FSFIN § 6-21-5, and max NOK 100 incl. VAT for VAT deduction on branded items under VAT Act § 8-3). Post such promotional items to 7420 or 7320.',
  'Ingen mva-fradrag (kode 0) på gaver over 100 kr inkl. mva. Reklameartikler med verdi inntil 100 kr inkl. mva kan gi 25 % mva-fradrag (kode 1).':
    'No VAT deduction (code 0) on gifts over NOK 100 incl. VAT. Promotional items up to NOK 100 incl. VAT may qualify for 25% input VAT (code 1).',
  'Skatteloven § 6-21, FSFIN § 6-21-5, mval. § 8-3 bokstav f, FMVA § 1-3-6':
    'Tax Act (Skatteloven) § 6-21, FSFIN § 6-21-5, VAT Act (mval.) § 8-3(f), FMVA § 1-3-6',

  'Forsikring (ansvars-, innbo-, drifts- og styreforsikring)':
    'Business insurance (liability, contents, operating, and D&O)',
  'Bedriftsforsikringer som ansvarsforsikring, innbo, bygg, maskiner og styreansvarsforsikring føres på 7500 Forsikringspremie. Forsikringstjenester er unntatt mva. Betaler du årsforsikring over årsskiftet, kan du periodisere den på /periodisering/.':
    'Business insurance such as liability, contents, building, machinery, and directors & officers (D&O) insurance is posted to 7500 Insurance premiums. Insurance services are exempt from VAT. If an annual premium spans a year-end, accrue it on /periodisering/.',
  'Ingen merverdiavgift (kode 0). Forsikring er unntatt mva.':
    'No VAT (code 0). Insurance is exempt from VAT.',
  'Skatteloven § 6-1, mval. § 3-6': 'Tax Act (Skatteloven) § 6-1, VAT Act (mval.) § 3-6',

  'Lovpålagt yrkesskadeforsikring for ansatte (også hvis du er eneste ansatt i eget AS) føres på 5920 eller 7500. Behandlingsforsikring (helseforsikring) betalt av arbeidsgiver er skattepliktig for den ansatte og skal innberettes i a-meldingen.':
    'Mandatory occupational injury insurance for employees (including when you are the sole employee of your own AS) is posted to 5920 or 7500. Employer-paid private health insurance is a taxable benefit for the employee and must be reported in the A-melding.',
  'Yrkesskadeforsikringsloven § 3, mval. § 3-6':
    'Occupational Injury Insurance Act § 3, VAT Act (mval.) § 3-6',

  'Bankgebyr, kortgebyr og betalingsformidling': 'Bank fees, card fees, and payment processing',
  'Månedsgebyr i nettbank, transaksjonsgebyrer, kortinnløsning (Stripe, Vipps, Nets) og årsgebyr på firmakort føres på 7770 Bank- og kortgebyr. Finansielle tjenester er unntatt mva, så dette skal aldri ha mva-fradrag.':
    'Monthly online banking fees, transaction charges, card acquiring (Stripe, Vipps, Nets), and annual corporate card fees are posted to 7770 Bank and card fees. Financial services are VAT-exempt, so never claim VAT deduction on these.',
  'Ingen merverdiavgift (kode 0). Bank- og betalingstjenester er unntatt mva.':
    'No VAT (code 0). Banking and payment services are exempt from VAT.',
  'Merverdiavgiftsloven § 3-6 bokstav c': 'VAT Act (Merverdiavgiftsloven) § 3-6(c)',

  'Regnskapsfører, revisor og regnskapshjelp': 'Accountant, auditor, and bookkeeping services',
  'Honorar til statsautorisert regnskapsfører, revisor eller annen økonomisk rådgiver føres på 6700 Fremmed tjeneste (regnskap, revisjon, juridisk).':
    'Fees to a state-authorised accountant, auditor, or other financial adviser are posted to 6700 External services (accounting, audit, legal).',

  'Advokat og juridisk bistand': 'Lawyers and legal advice',
  'Advokathonorar og juridisk rådgivning knyttet til driften føres på 6720 (eller 6700). Gjelder advokathjelpen stiftelse, oppkjøp av aksjer eller private forhold, kan skatte- og mva-fradraget være begrenset eller avskåret.':
    'Legal fees related to operations are posted to 6720 (or 6700). If legal assistance relates to incorporation, share acquisitions, or private matters, tax and VAT deductibility may be limited or disallowed.',
  '25 % inngående mva (kode 1) når bistanden gjelder avgiftspliktig virksomhet.':
    '25% input VAT (code 1) when the legal advice relates to VAT-liable operations.',

  'Markedsføring og annonsering fra norsk leverandør':
    'Marketing and advertising from a Norwegian supplier',
  'Annonsering i norske medier, Finn.no, reklamebyrå, grafisk design og trykksaker fra norsk leverandør føres på 7320 Reklame og markedsføring.':
    'Advertising in Norwegian media, Finn.no, ad agencies, graphic design, and printed materials from a Norwegian supplier are posted to 7320 Advertising and marketing.',

  'Annonsering fra utlandet (Meta, Google Ads, LinkedIn)':
    'Advertising from abroad (Meta, Google Ads, LinkedIn)',
  'Annonsering hos Meta (Irland), Google Ads (Irland), LinkedIn og tilsvarende utenlandske plattformer faktureres uten norsk mva når du oppgir ditt norske orgnr. Før kostnaden på 7320 med omvendt avgiftsplikt (kode 86 ved fradragsrett, kode 87 uten fradragsrett).':
    'Advertising on Meta (Ireland), Google Ads (Ireland), LinkedIn, and similar foreign platforms is invoiced without Norwegian VAT when you supply your Norwegian org. no. Post to 7320 with reverse-charge VAT (code 86 if deductible, code 87 if not).',
  'Omvendt avgiftsplikt 25 %: bruk kode 86 (med fradragsrett) eller kode 87 (uten fradragsrett).':
    'Reverse-charge VAT 25%: use code 86 (with right to deduct) or code 87 (without right to deduct).',

  'Fly, tog, buss og taxi på tjenestereise': 'Flights, trains, buses, and taxis on business travel',
  'Billetter til fly, tog, buss, trikk og taxi på yrkesreise føres på 7140 Reisekostnad. Innenlands persontransport i Norge har 12 % mva (kode 13). Utenlandsreiser og internasjonale flybilletter har ikke norsk mva og føres med kode 0. Ansattes utlegg og reiseregninger kan også registreres direkte på /reise/.':
    'Tickets for flights, trains, buses, trams, and taxis on business travel are posted to 7140 Travel expenses. Domestic passenger transport in Norway carries 12% VAT (code 13). Foreign travel and international flights have no Norwegian VAT and use code 0. Employee outlays and travel claims can also be recorded directly on /reise/.',
  '12 % inngående mva (kode 13) for innenlands persontransport. Kode 0 for utland.':
    '12% input VAT (code 13) for domestic passenger transport. Code 0 for international travel.',
  'Merverdiavgiftsloven § 5-3 og § 8-1, skatteloven § 6-1':
    'VAT Act (Merverdiavgiftsloven) §§ 5-3 and 8-1, Tax Act (Skatteloven) § 6-1',

  'Hotell og overnatting på tjenestereise': 'Hotels and accommodation on business travel',
  'Hotellrom og overnatting på tjenestereise føres på 7140 Reisekostnad. I Norge er romutleie 12 % mva (kode 13), mens frokost og mat på hotellregningen har 25 % mva som IKKE er fradragsberettiget. Splitt derfor fakturaen på to linjer: rom med kode 13 og frokost/mat med kode 0. Utenlandske hotell føres uten norsk mva (kode 0).':
    'Hotel rooms and lodging on business travel are posted to 7140 Travel expenses. In Norway, room accommodation carries 12% VAT (code 13), whereas breakfast and food on the hotel bill carry 25% VAT which is NOT deductible. Split the invoice into two lines: room with code 13 and breakfast/food with code 0. Foreign hotels are posted without Norwegian VAT (code 0).',
  '12 % inngående mva (kode 13) på selve rommet i Norge. Ingen mva-fradrag (kode 0) på frokost/servering og på hotell i utlandet.':
    '12% input VAT (code 13) on the room in Norway. No VAT deduction (code 0) on breakfast/meals or foreign hotels.',
  'Merverdiavgiftsloven § 5-5 og § 8-3 første ledd bokstav d':
    'VAT Act (Merverdiavgiftsloven) §§ 5-5 and 8-3(1)(d)',

  'Diett og reisegodtgjørelse til ansatte': 'Per diem (diett) and travel allowances for employees',
  'Skattefri diett og nattillegg etter statens satser (for eksempel 678 kr/døgn med overnatting på hotell i 2026) er opplysningspliktig på a-meldingen og føres på 7150 Diettkostnad, opplysningspliktig. Mat etter kvittering på tjenestereise føres på 7160 (ikke opplysningspliktig). Registrer hele reisen på /reise/ så Myntos beregner 2026-satsene automatisk.':
    'Tax-free per diem and overnight allowances at statutory Norwegian rates (e.g. NOK 678/day for hotel stays in 2026) must be reported in the A-melding and posted to 7150 Per diem allowance, reportable. Meals reimbursed by receipt on business travel go to 7160 (non-reportable). Record the trip on /reise/ so Myntos calculates the 2026 rates automatically.',
  'Ingen merverdiavgift (kode 0) på diettgodtgjørelse og mat etter regning.':
    'No VAT (code 0) on per diem allowances and meals by receipt.',
  'Skattedirektoratets forskuddssatser 2026, mval. § 8-3 bokstav d':
    'Norwegian Tax Administration 2026 rates, VAT Act (mval.) § 8-3(d)',

  'Kilometergodtgjørelse til ansatt med privat bil':
    'Mileage allowance (kilometergodtgjørelse) for an employee using a private car',
  'Når en ansatt (inkludert ansatt eier i eget AS) bruker privat bil i yrket, kan selskapet utbetale skattefri kilometergodtgjørelse på 3,50 kr per km (2026-sats). Kjøringen må dokumenteres med dato, fra/til, formål og antall km, og føres på 7100 Bilgodtgjørelse, opplysningspliktig. Bruk /reise/ for automatisk beregning og bokføring mot 2910.':
    'When an employee (including an employed owner of an AS) uses a private car for business, the company may pay a tax-free mileage allowance of NOK 3.50/km (2026 rate). Trips must be documented with date, origin/destination, purpose, and distance, and posted to 7100 Mileage allowance, reportable. Use /reise/ for automatic calculation and posting against 2910.',
  'Skattedirektoratets satser 2026, skattebetalingsforskriften § 5-6-12':
    'Norwegian Tax Administration 2026 rates, Tax Payment Regulations § 5-6-12',

  'Privat bil i næring for ENK (inntil 6 000 km)':
    'Private car used for business in an ENK (up to 6,000 km)',
  'Driver du ENK og kjører privat bil under 6 000 km i næring per år, får du et standardfradrag på 3,50 kr per km (2026) i stedet for å føre drivstoff og verkstedregninger i regnskapet. Kjøreboken føres på /reise/, som debiterer 7080 Bruk av privat bil i næring (ENK) og krediterer 2060 Privatkonto. Kjører du over 6 000 km i året, regnes bilen som yrkesbil og skal inn i regnskapet.':
    "If you run an ENK and drive a private car under 6,000 km/year for business, you receive a standard deduction of NOK 3.50/km (2026) instead of booking fuel and repair bills. Keep the mileage log on /reise/, which debits 7080 Business use of private car (ENK) and credits 2060 Owner's account. Driving over 6,000 km/year classifies the car as a business vehicle that must be included in the accounts.",
  'Ingen merverdiavgift (kode 0). Kjørebokfradrag gir ikke mva-fradrag.':
    'No VAT (code 0). Mileage log deductions do not give a VAT deduction.',
  'Skatteloven § 6-12, takseringsreglene (6 000 km-grensen)':
    'Tax Act (Skatteloven) § 6-12, Valuation Rules (6,000 km threshold)',

  'Firmabil og næringsbil (drivstoff, lading, service, dekk)':
    'Company car and commercial vehicle (fuel, charging, service, tyres)',
  'Kostnader til bedriftens egen bil føres på 7000 Drivstoff og bilkostnad (eller spesifisert på 7020 Vedlikehold og 7040 Forsikring/avgifter). For personbil er det IKKE mva-fradrag på kjøp, drift, lading eller vedlikehold. For varebil klasse 2 (grønne skilter) og lastebil kan du kreve 25 % mva-fradrag.':
    'Costs for a company-owned vehicle are posted to 7000 Fuel and vehicle expenses (or broken down into 7020 Maintenance and 7040 Insurance/taxes). For passenger cars there is NO VAT deduction on purchase, running costs, charging, or maintenance. For class 2 commercial vans (green plates) and lorries you may claim 25% input VAT.',
  'Personbil: ingen mva-fradrag (kode 0). Varebil klasse 2 / lastebil: 25 % inngående mva (kode 1) på drivstoff, lading og service, kode 0 på forsikring og avgifter.':
    'Passenger car: no VAT deduction (code 0). Class 2 commercial van / lorry: 25% input VAT (code 1) on fuel, charging, and service; code 0 on insurance and vehicle taxes.',
  'Merverdiavgiftsloven § 8-4, skatteloven § 6-1':
    'VAT Act (Merverdiavgiftsloven) § 8-4, Tax Act (Skatteloven) § 6-1',

  'Parkering, bompenger og ferge': 'Parking, road tolls, and ferries',
  'Bompenger, ferge og parkering på yrkesreise føres på 7140 Reisekostnad (eller 7000 for bedriftens egen bil). Bompenger er offentlig avgift uten mva, og parkering for personbil gir ikke mva-fradrag. For varebil klasse 2 kan parkering ha 25 % mva-fradrag (kode 1).':
    'Road tolls, ferries, and parking on business travel are posted to 7140 Travel expenses (or 7000 for a company vehicle). Road tolls are public charges without VAT, and parking for passenger cars carries no VAT deduction. For class 2 commercial vans, parking may qualify for 25% input VAT (code 1).',
  'Bompenger: kode 0. Ferge med bil: 12 % mva (kode 13) på persontransport for yrkesreise. Parkering: kode 0 for personbil, kode 1 (25 %) for varebil klasse 2.':
    'Tolls: code 0. Car ferry: 12% VAT (code 13) on passenger transport for business trips. Parking: code 0 for passenger cars, code 1 (25%) for class 2 vans.',
  'Merverdiavgiftsloven § 8-4 og § 5-3': 'VAT Act (Merverdiavgiftsloven) §§ 8-4 and 5-3',

  'Varekjøp fra norsk leverandør (videresalg og råvarer)':
    'Purchase of goods from a Norwegian supplier (resale and raw materials)',
  'Varer du kjøper inn for videresalg eller som går direkte inn i produksjon av varer/tjenester du selger, føres på 4000 Varekjøp. Ubetalte leverandørfakturaer kan føres på /leverandorfaktura/ (eller fra /innkommende/ ved EHF/e-post).':
    'Goods purchased for resale or directly entering production of goods/services you sell are posted to 4000 Purchases of goods. Unpaid supplier invoices can be booked on /leverandorfaktura/ (or from /innkommende/ for EHF/email invoices).',
  '25 % inngående mva (kode 1), eller 15 % (kode 11) for næringsmidler.':
    '25% input VAT (code 1), or 15% (code 11) for foodstuffs.',

  'Vareimport fra utlandet og innførselsmva': 'Importing goods from abroad and import VAT',
  'Når en mva-registrert bedrift importerer varer fra utlandet (for eksempel fra Kina, EU, USA, AliExpress, Temu eller Amazon), fakturerer leverandøren uten norsk mva (VOEC-ordningen gjelder bare forbrukere, ikke næringsdrivende). Selve varekjøpet føres på 4000 med kode 81 (25 % innførselsmva med fradragsrett) eller kode 83 (15 % matvarer) basert på tolldeklarasjonen. Får du regning fra speditør (UPS, DHL, FedEx eller Posten) med både «Utlegg MVA» og mva-fritt «Utleggsgebyr» / omfortolling, føres det som et sammensatt bilag: mva-beløpet på 2710 med kode 14 (eller 15) og utleggsgebyret på 4000 (eller 6100) med kode 0.':
    'When a VAT-registered company imports goods from abroad (for example from China, the EU, the US, AliExpress, Temu, or Amazon), the supplier invoices without Norwegian VAT (the VOEC scheme applies only to consumers, not businesses). Post the goods purchase to 4000 with code 81 (25% deductible import VAT) or code 83 (15% foodstuffs) based on the customs declaration. If you receive an invoice from a courier (UPS, DHL, FedEx, or Posten) with both "VAT outlay" and a VAT-free customs handling fee, record it as a composite voucher: the VAT amount on 2710 with code 14 (or 15) and the handling fee on 4000 (or 6100) with code 0.',
  'Innførsel med omvendt avgiftsplikt: kode 81 (25 %, fradragsrett) eller kode 83 (15 %, mat). Ren mva-faktura fra speditør/tollpass: kode 14 (25 %) eller 15 (15 %), og kode 0 på mva-fritt utleggsgebyr.':
    'Reverse-charge import: code 81 (25%, deductible) or code 83 (15%, food). Pure VAT invoice from freight forwarder/customs: code 14 (25%) or 15 (15%), and code 0 on the VAT-free handling fee.',
  'Merverdiavgiftsloven § 11-1 annet ledd og § 8-1':
    'VAT Act (Merverdiavgiftsloven) §§ 11-1(2) and 8-1',

  'Frakt, budbil og transport ved salg': 'Freight, courier, and shipping on sales',
  'Fraktkostnader for å sende varer til kunder føres på 6100 Frakt og transportkostnad ved salg. Frakt på innkjøpte varer (inngående frakt) kan føres sammen med varekjøpet på 4000.':
    'Shipping costs for delivering goods to customers are posted to 6100 Freight and outbound shipping costs. Inbound freight on purchased goods may be posted together with the goods on 4000.',
  '25 % inngående mva (kode 1) i Norge. Kode 0 ved grenseoverskridende varetransport.':
    '25% input VAT (code 1) in Norway. Code 0 for cross-border freight transport.',
  'Merverdiavgiftsloven § 6-28 og § 8-1': 'VAT Act (Merverdiavgiftsloven) §§ 6-28 and 8-1',

  'Porto, frimerker og brevpost': 'Postage, stamps, and letter mail',
  'Porto, frimerker, postboksleie og mindre postsendinger føres på 6940 Porto (eller 6800 Kontorrekvisita).':
    'Postage, stamps, PO box rental, and small mailings are posted to 6940 Postage (or 6800 Office supplies).',

  'Leie av utstyr, maskiner og leasing av bil':
    'Equipment/machinery rental and vehicle leasing',
  'Løpende leie av maskiner, verktøy, kaffemaskin, skriver eller utstyr føres på 6400. Langtidsleie/leasing av bil føres på 6440. Husk at leasing av personbil IKKE gir mva-fradrag, mens utstyr og varebil klasse 2 gir 25 % mva-fradrag.':
    'Ongoing rental of machinery, tools, coffee machines, printers, or equipment is posted to 6400. Long-term vehicle rental/leasing goes to 6440. Remember that passenger car leasing gives NO VAT deduction, whereas equipment and class 2 commercial vans qualify for 25% input VAT.',
  '25 % inngående mva (kode 1) for maskiner, utstyr og varebil klasse 2. Ingen mva-fradrag (kode 0) for leasing av personbil.':
    '25% input VAT (code 1) for machinery, equipment, and class 2 vans. No VAT deduction (code 0) for passenger car leasing.',

  'Fastlønn, feriepenger, arbeidsgiveravgift og OTP':
    "Salaries, holiday pay, employer's NIC (AGA), and occupational pension (OTP)",
  'Lønn til ansatte (inkludert deg selv når du vil ta ut penger fra eget AS) skal kjøres gjennom /lonn/ og innrapporteres i a-meldingen på /amelding/. Myntos posterer bruttolønn på 5000, feriepenger på 5020, arbeidsgiveravgift på 5400/5401 og OTP på 5940 automatisk. Fra 1. januar 2026 er skattetrekkskonto (1950) avviklet: forskuddstrekk på 2600 betales direkte til Skatteetaten senest første virkedag etter lønnsutbetaling.':
    "Salaries to employees (including yourself when drawing money from your own AS) must be run through /lonn/ and reported in the A-melding on /amelding/. Myntos automatically posts gross salary to 5000, holiday pay to 5020, employer's NIC (AGA) to 5400/5401, and OTP to 5940. From 1 January 2026 the tax withholding bank account (1950) is abolished: withholding tax on 2600 is paid directly to Skatteetaten no later than the first business day after payday.",
  'Ingen merverdiavgift (kode 0). Lønn og personalkostnader er utenfor mva-loven.':
    'No VAT (code 0). Payroll and personnel costs are outside the VAT Act.',
  'Skattebetalingsloven § 5-12 (2026-reformen), a-opplysningsloven, OTP-loven':
    'Tax Payment Act § 5-12 (2026 reform), A-melding Act, Mandatory Occupational Pension (OTP) Act',

  'Sykepenger, arbeidsgiverperiode (16 dager) og refusjon fra NAV':
    'Sick pay, employer period (16 days), and NAV reimbursement',
  'Når en ansatt er sykmeldt, betaler arbeidsgiver sykepenger i arbeidsgiverperioden de første 16 kalenderdagene som vanlig lønn på konto 5000 (med arbeidsgiveravgift på 5400 og feriepenger på 5020). Fra og med dag 17 overtar NAV sykepengene etter at du sender inntektsmelding fra /fravaer/ (begrenset oppad til 6G). Forskutterer bedriften lønn utover dag 16, bokføres refusjonskravet mot NAV på debet 1579 Krav på refusjon fra NAV mot kredit 5800 Refusjon av sykepenger (samt tilhørende reduksjon av arbeidsgiveravgift på 5400). NAV dekker feriepenger av sykepenger kun for de første 48 sykepengedagene i opptjeningsåret. I et ENK har eier uten ansatte 16 dagers ventetid før eventuell utbetaling direkte fra NAV.':
    "When an employee is on sick leave, the employer pays sick pay during the 16-calendar-day employer period as ordinary salary on account 5000 (with employer's NIC on 5400 and holiday pay on 5020). From day 17 onwards, NAV takes over sick pay after you submit an income report from /fravaer/ (capped at 6G). If the company advances salary beyond day 16, book the NAV reimbursement claim as debit 1579 Claims for NAV reimbursement and credit 5800 Sick pay reimbursement (plus the corresponding employer's NIC reduction on 5400). NAV covers holiday pay on sick pay only for the first 48 sick-leave days in the earning year. In an ENK without employees, the owner has a 16-day waiting period before any direct NAV payout.",
  'Ingen merverdiavgift (kode 0). Lønn og NAV-refusjoner er utenfor mva-loven.':
    'No VAT (code 0). Payroll and NAV reimbursements are outside the VAT Act.',
  'Folketrygdloven § 8-19, § 8-22 og § 8-33, ferieloven § 10 nr. 4':
    'National Insurance Act §§ 8-19, 8-22, and 8-33, Holiday Act § 10(4)',

  'Utbytte og uttak av penger til aksjonærer i AS':
    'Dividends and drawing money for shareholders in an AS',
  'I et AS er selskapet en egen juridisk person, så du kan ikke gjøre vanlig privatuttak slik som i ENK. Lovlige måter å ta ut penger fra et AS på er vanlig lønn (5000 via /lonn/), vedtatt utbytte fra fri egenkapital, eller tilbakebetaling av dokumenterte utlegg (2910) og lån du tidligere har gitt selskapet (2255/2915). Utbytte er disponering av overskudd (ikke kostnad): ved årsavslutning debiteres 8920 og krediteres 2800 Avsatt utbytte, og ved utbetaling etter generalforsamlingsvedtak debiteres 2800 mot 1920 Bankinnskudd. Registrer utbytte på /aksjonaer/ for riktig RF-1086. Advarsel: lån eller uformelle uttak fra AS til personlig aksjonær (aksjonærlån) beskattes som hovedregel umiddelbart som utbytte etter skatteloven § 10-11 uten fradrag for selskapet.':
    'In an AS, the company is a separate legal entity, so you cannot make ordinary private drawings as in an ENK. Lawful ways to take money out of an AS are ordinary salary (5000 via /lonn/), approved dividends from distributable equity, or repayment of documented outlays (2910) and loans you previously made to the company (2255/2915). Dividends are an allocation of profit (not an expense): at year-end debit 8920 and credit 2800 Proposed dividends, and on payment after general meeting approval debit 2800 against 1920 Bank deposits. Register dividends on /aksjonaer/ for accurate RF-1086 reporting. Warning: loans or informal withdrawals from an AS to a personal shareholder (shareholder loans) are generally taxed immediately as dividends under Tax Act § 10-11 with no deduction for the company.',
  'Aksjeloven § 8-1 og § 8-2, skatteloven § 10-11, skatteforvaltningsloven § 7-7 (RF-1086)':
    'Limited Liability Companies Act (Aksjeloven) §§ 8-1 and 8-2, Tax Act § 10-11, Tax Administration Act § 7-7 (RF-1086)',

  'Privatuttak og innskudd av egne penger (ENK)':
    'Private withdrawals and owner deposits (ENK)',
  'I et enkeltpersonforetak (ENK) kan du ikke ansette deg selv eller ta ut lønn. Penger du overfører fra firmakonto til privat forbruk føres som «Uttak til eier» på 2060 Privatkonto (ikke en kostnad). Setter du inn egne penger i foretaket, føres det som «Innskudd fra eier» på 2050 (ikke inntekt). Du skatter av overskuddet i foretaket uansett hvor mye du tar ut.':
    "In a sole proprietorship (ENK) you cannot employ yourself or draw a salary. Transfers from the business account for private consumption are recorded as an owner withdrawal on 2060 Owner's private account (not an expense). Injecting your own funds is recorded as an owner deposit on 2050 (not income). You are taxed on the business profit regardless of how much you withdraw.",
  'Skatteloven § 12-10, regnskapsloven / NS 4102 klasse 2':
    'Tax Act (Skatteloven) § 12-10, Accounting Act / NS 4102 class 2',

  'Forskuddsskatt og selskapsskatt i AS': 'Advance tax and corporate income tax in an AS',
  'Et AS betaler forskuddsskatt i to terminer (15. februar og 15. april året etter inntektsåret). Selve skattekostnaden (22 %) bokføres ved årsavslutning på 8300 mot 2500 Betalbar skatt. Når du betaler forskuddsskatt eller restskatt til Skatteetaten, føres utbetalingen mot 2540 (eller direkte mot 2500) slik at skattegjelden gjøres opp. Skatt er aldri en fradragsberettiget driftskostnad.':
    'An AS pays advance corporate tax in two instalments (15 February and 15 April of the following year). The 22% tax expense is booked at year-end on 8300 against 2500 Tax payable. When paying advance or residual tax to Skatteetaten, post the payment against 2540 (or directly against 2500) to settle the liability. Income tax is never a deductible operating expense.',
  'Skattebetalingsloven § 10-20, skatteloven § 6-15':
    'Tax Payment Act § 10-20, Tax Act (Skatteloven) § 6-15',

  'Forskuddsskatt for eier i ENK': 'Advance tax (forskuddsskatt) for an ENK owner',
  'I et enkeltpersonforetak (ENK) er det du personlig som er skattesubjekt, ikke foretaket. Betaler du forskuddsskatt fra firmakontoen, skal den føres som «Uttak til eier» på 2060 Privatkonto. Den er ikke en driftskostnad og gir ikke fradrag i næringsregnskapet.':
    "In an ENK, you personally, not the business, are the taxpayer. If you pay advance tax from the business bank account, record it as an owner withdrawal on 2060 Owner's private account. It is not a business expense and gives no deduction in the business accounts.",
  'Skatteloven § 2-1 og § 6-15': 'Tax Act (Skatteloven) §§ 2-1 and 6-15',

  'Stiftelseskostnader og registreringsgebyr i Brønnøysund':
    'Incorporation costs and Brønnøysund registration fees',
  'Registreringsgebyr til Brønnøysundregistrene ved stiftelse av selskap er et offentlig gebyr uten mva. Før gebyret på 7790 Annen driftskostnad (eller 6700 hvis det gjelder advokat/revisor ved stiftelsen). Merk at et AS kan dekke stiftelseskostnader av aksjekapitalen når dette er oppgitt i stiftelsesdokumentet.':
    'Registration fees paid to Brønnøysundregistrene on incorporation are public fees without VAT. Post to 7790 Other operating expenses (or 6700 for lawyer/auditor fees on incorporation). Note that an AS may cover incorporation expenses out of share capital if stated in the memorandum of association.',
  'Ingen merverdiavgift (kode 0) på gebyr til Brønnøysundregistrene.':
    'No VAT (code 0) on fees paid to Brønnøysundregistrene.',
  'Aksjeloven § 2-5, skatteloven § 6-1':
    'Limited Liability Companies Act (Aksjeloven) § 2-5, Tax Act (Skatteloven) § 6-1',

  'Kurs, konferanser og faglig oppdatering':
    'Courses, conferences, and professional development',
  'Fagkurs, seminarer og oppdatering som holder kunnskapen ved like innen dagens virksomhet er fradragsberettiget og føres på 6860 Møte, kurs og oppdatering (eller 7790). Merk at grunnutdanning for å komme inn i et nytt yrke normalt ikke gir skattefradrag. Undervisning er ofte mva-unntatt, mens kommersielle konferanser ofte har 25 % mva.':
    'Professional courses, seminars, and continuing education that maintain skills in your current trade are deductible and posted to 6860 Meetings, courses, and professional development (or 7790). Basic education to enter a new profession is normally not deductible. Education is often VAT-exempt, whereas commercial conferences often carry 25% VAT.',
  'Følg fakturaen: kode 0 hvis undervisning/kurs er mva-unntatt, kode 1 (25 %) når norsk mva står på fakturaen (unntatt eventuell serveringsandel).':
    'Follow the invoice: code 0 if education/courses are VAT-exempt, code 1 (25%) when Norwegian VAT is charged (excluding any catering portion).',
  'Skatteloven § 6-1, mval. § 3-5': 'Tax Act (Skatteloven) § 6-1, VAT Act (mval.) § 3-5',

  'Faglitteratur, bøker og aviser': 'Professional literature, books, and newspapers',
  'Fagbøker, oppslagsverk og bransjetidsskrifter som er relevante for driften føres på 6840 Aviser, tidsskrifter og faglitteratur (eller 6800). Trykte bøker, e-bøker og elektroniske nyhetstjenester er fritatt for mva (0 %).':
    'Reference books and trade journals relevant to your business are posted to 6840 Newspapers, journals, and professional literature (or 6800). Printed books, e-books, and electronic news services are zero-rated for VAT (0%).',
  '0 % mva (kode 0) på bøker, aviser og digitale nyheter. 25 % (kode 1) på øvrige blader.':
    '0% VAT (code 0) on books, newspapers, and digital news. 25% (code 1) on other magazines.',
  'Merverdiavgiftsloven § 6-1, § 6-3 og § 6-4':
    'VAT Act (Merverdiavgiftsloven) §§ 6-1, 6-3, and 6-4',

  'Kontingenter til bransjeforening og fagorganisasjon':
    'Trade association and union membership dues',
  'Kontingent til arbeidsgiverforening eller landsomfattende yrkes- og næringsorganisasjon med fradragsrett føres på 7400 (innenfor skattelovens beløpsgrenser). Øvrige medlemskap og foreningskontingenter uten skattefradrag føres på 7410. Kontingenter er normalt unntatt mva.':
    'Dues to an employers’ association or qualifying national trade/professional organisation are posted to 7400 (within statutory Tax Act caps). Other non-deductible memberships and association dues go to 7410. Membership dues are normally VAT-exempt.',
  'Ingen merverdiavgift (kode 0) på ordinære medlemskontingenter.':
    'No VAT (code 0) on ordinary membership dues.',
  'Skatteloven § 6-19 og § 6-20, mval. § 3-13':
    'Tax Act (Skatteloven) §§ 6-19 and 6-20, VAT Act (mval.) § 3-13',

  'Bøter, parkeringsbot og fartsbot': 'Fines, parking tickets, and speeding tickets',
  'Bøter, fartsbøter, parkeringsgebyrer og kontrollsanksjoner gir IKKE skattefradrag (det samme gjelder tvangsmulkt og forsinkelsesgebyr til det offentlige). Før på 7798 Annen kostnad, ikke fradragsberettiget slik at posten er enkel å skille ut ved skattemeldingen.':
    'Fines, speeding tickets, parking charges, and penalty fares are NOT tax-deductible (the same applies to coercive fines and public late fees). Post to 7798 Other expenses, non-deductible so the amount is easy to exclude on the tax return.',
  'Skatteloven § 6-1 (ikke-fradragsberettigede sanksjoner)':
    'Tax Act (Skatteloven) § 6-1 (non-deductible penalties)',

  'Tvangsmulkt, forsinkelsesgebyr og tilleggsskatt':
    'Coercive fines, late-filing penalties, and additional tax',
  'Tvangsmulkt fra Skatteetaten (ved for sen mva-melding, a-melding, aksjonærregisteroppgave eller skattemelding), forsinkelsesgebyr fra Brønnøysundregistrene (ved for sent årsregnskap) og tilleggsskatt gir IKKE skattefradrag (skatteloven § 6-1). Før beløpet på 7798 Annen kostnad, ikke fradragsberettiget med kode 0. Satsene beregnes i rettsgebyr (R), der 1 R er 1 380 kr i 2027 (1 345 kr i 2026): tvangsmulkt hos Skatteetaten er normalt 0,5 R per dag (0,1 R per ansatt per dag for a-melding), mens forsinkelsesgebyr for årsregnskap er 1 R per uke (uke 1-8), 2 R per uke (uke 9-18) og 3 R per uke (uke 19-26). Følg alle lovpålagte frister på /frister/ for å unngå gebyrer.':
    'Coercive fines from Skatteetaten (for late VAT returns, A-melding, shareholder register statements, or tax returns), late-filing penalties from Brønnøysundregistrene (for late annual accounts), and additional tax are NOT tax-deductible (Tax Act § 6-1). Post to 7798 Other expenses, non-deductible with code 0. Rates are set in court fee units (R), where 1 R is NOK 1,380 in 2027 (NOK 1,345 in 2026): Skatteetaten coercive fines are normally 0.5 R per day (0.1 R per employee per day for A-melding), while late penalties for annual accounts are 1 R per week (weeks 1-8), 2 R per week (weeks 9-18), and 3 R per week (weeks 19-26). Track all statutory deadlines on /frister/ to avoid penalties.',
  'Ingen merverdiavgift (kode 0). Offentlige sanksjoner er utenfor mva-loven.':
    'No VAT (code 0). Public penalties are outside the VAT Act.',
  'Skatteloven § 6-1, skatteforvaltningsloven § 14-1, regnskapsloven § 8-3, rettsgebyrloven § 1 (2027: 1 R = 1 380 kr; 2026: 1 345 kr)':
    'Tax Act § 6-1, Tax Administration Act § 14-1, Accounting Act § 8-3, Court Fees Act § 1 (2027: 1 R = NOK 1,380; 2026: NOK 1,345)',

  'Salgsinntekt (varer og tjenester, med eller uten mva)':
    'Sales revenue (goods and services, with or without VAT)',
  'Ordinært avgiftspliktig salg i Norge føres på 3000 (25 %, kode 3), 3010 (15 % mat, kode 31) eller 3020 (12 % persontransport/overnatting, kode 33). Avgiftsfritt salg (0 % mva, f.eks. bøker) og vanlig salg før mva-registrering føres på 3100, mens omsetning unntatt fra mva-loven (f.eks. helse eller undervisning) føres på 3200 (kode 6, teller ikke mot 50 000 kr-grensen). Salg til kunder i utlandet (utførsel) føres på 3120 (kode 52). Opprett faktura på /faktura/ for automatisk nummerering, EHF og reskontro.':
    'Standard taxable sales in Norway go to 3000 (25%, code 3), 3010 (15% food, code 31), or 3020 (12% passenger transport/lodging, code 33). Zero-rated sales (0% VAT, e.g. books) and ordinary sales before VAT registration go to 3100, while turnover exempt from the VAT Act (e.g. healthcare or education) goes to 3200 (code 6, excluded from the 50,000 NOK threshold). Exports to foreign customers go to 3120 (code 52). Issue invoices on /faktura/ for automatic numbering, EHF, and sub-ledger tracking.',
  'Kode 3 (25 %), kode 31 (15 %), kode 33 (12 %), kode 6 (utenfor mva) eller kode 52 (eksport 0 %).':
    'Code 3 (25%), code 31 (15%), code 33 (12%), code 6 (outside VAT), or code 52 (exports 0%).',
  'Bokføringsforskriften § 5-1, mval. § 3-1, § 5-1 og § 6-21':
    'Bookkeeping Regulations § 5-1, VAT Act (mval.) §§ 3-1, 5-1, and 6-21',

  'Tap på fordring (kunde som ikke betaler)': 'Bad debt write-off (unpaid customer invoice)',
  'Når en kundefaktura er endelig konstatert tapt (for eksempel konkurs, avsluttet inkasso eller foreldet krav), føres tapet på 7830 Tap på fordringer mot 1500 Kundefordringer. Du kan også kreve tilbake utgående mva du tidligere innbetalte på salget. I Myntos gjør du dette direkte på fakturaen under /faktura/ («Tap på fordring»), eller som justering på /mva-justeringer/.':
    'When a customer invoice is finally established as uncollectible (e.g. bankruptcy, closed debt collection, or time-barred claim), post the loss to 7830 Bad debt write-offs against 1500 Accounts receivable. You may also reclaim the output VAT previously paid on the sale. In Myntos, do this directly on the invoice under /faktura/ or as an adjustment on /mva-justeringer/.',
  'Tilbakeføring av tidligere beregnet mva med spesifikasjon «tapPåKrav» i mva-meldingen.':
    'Reversal of previously reported output VAT with specification "tapPåKrav" on the VAT return.',
  'Skatteloven § 6-2 annet ledd, mval. § 4-7 første ledd':
    'Tax Act (Skatteloven) § 6-2(2), VAT Act (mval.) § 4-7(1)',

  'Purregebyr og forsinkelsesrente til kunde':
    'Payment reminder fee and late-payment interest charged to a customer',
  'Purregebyr og B2B standardkompensasjon føres på 3900 Annen driftsinntekt og forsinkelsesrente på 8050 Renteinntekt, begge uten mva. Maksimalt purregebyr er 38 kr (1/20 av inkassosatsen på 750 kr fra 2026, tidligst 14 dager etter forfall med minst 14 dagers ny frist, maks to gebyrbelagte varsler). Ved salg til næringsdrivende (B2B) kan du i stedet kreve standardkompensasjon på 420 kr i 1. halvår 2027 (2026: 460 kr i 1. halvår og 430 kr i 2. halvår), som ikke kan kombineres med purregebyr på samme krav. Lovbestemt forsinkelsesrente er 12,50 % p.a. i 1. halvår 2027 (FOR-2026-12-17-2976; 2026: 12,00 % i 1. halvår og 12,25 % i 2. halvår). Send purring og inkassovarsel direkte fra den forfalte fakturaen på /faktura/.':
    'Reminder fees and B2B standard compensation go to 3900 Other operating income and late-payment interest goes to 8050 Interest income, both without VAT. The maximum reminder fee is NOK 38 (1/20 of the NOK 750 debt collection rate from 2026, no earlier than 14 days after due date with at least 14 days new deadline, max two fee-bearing notices). On B2B sales you may instead claim standard compensation of NOK 420 in H1 2027 (2026: NOK 460 in H1 and NOK 430 in H2), which cannot be combined with a reminder fee on the same claim. Statutory late-payment interest is 12.50% p.a. in H1 2027 (FOR-2026-12-17-2976; 2026: 12.00% in H1 and 12.25% in H2). Send payment reminders and debt collection notices directly from the overdue invoice on /faktura/.',
  'Ingen merverdiavgift (kode 0). Purregebyr og forsinkelsesrente er unntatt mva.':
    'No VAT (code 0). Reminder fees and late-payment interest are exempt from VAT.',
  'Inkassoforskriften § 1-2 og § 1-3, forsinkelsesrenteloven § 3 og § 3a, FOR-2026-12-17-2976, mval. § 3-6':
    'Debt Collection Regulations §§ 1-2 and 1-3, Late Payment Interest Act §§ 3 and 3a, FOR-2026-12-17-2976, VAT Act (mval.) § 3-6',

  'Sammensatt bilag (dele opp én betaling på flere linjer eller mva-satser)':
    'Composite voucher (splitting one payment across multiple lines or VAT rates)',
  'Når én betaling eller kvittering gjelder to eller flere kostnadstyper eller ulike mva-satser, fører du et sammensatt bilag på /kontantstrom/ («Legg til linje») slik at hver del får riktig konto og mva-kode. Typiske eksempler er faktura fra UPS, DHL eller FedEx der «Utlegg MVA» føres på 2710 med kode 14 (25 % innførselsmva) og mva-fritt «Utleggsgebyr» føres på 4000 (eller 6100) med kode 0, kvittering med både 15 % mat og 25 % utstyr, hotellregning (rom 12 % kode 13, frokost kode 0), lånetrekk (avdrag på 2220 og renter på 8150) eller gårdsavregninger fra Tine og Nortura med trekk og tillegg.':
    'When one payment or receipt covers two or more expense types or different VAT rates, record a composite voucher on /kontantstrom/ ("Add line") so each part gets the right account and VAT code. Typical examples are invoices from UPS, DHL, or FedEx where "VAT outlay" goes to 2710 with code 14 (25% import VAT) and the VAT-free handling fee goes to 4000 (or 6100) with code 0, receipts with both 15% food and 25% equipment, hotel bills (room 12% code 13, breakfast code 0), loan instalments (principal on 2220 and interest on 8150), or farm settlements from Tine and Nortura with deductions and supplements.',
  'Velg riktig mva-kode på hver linje (for eksempel kode 14 på 2710 for utlegg mva og kode 0 på 4000 for utleggsgebyr, eller kode 11 for 15 % og kode 1 for 25 %).':
    'Choose the right VAT code on each line (for example code 14 on 2710 for import VAT outlay and code 0 on 4000 for handling fee, or code 11 for 15% and code 1 for 25%).',
  'Bokføringsloven § 7, bokføringsforskriften § 5-1, mval. § 8-1':
    'Bookkeeping Act § 7, Bookkeeping Regulations § 5-1, VAT Act (mval.) § 8-1',

  'Rette feil eller reversere bokført bilag (kan ikke slettes)':
    'Correcting mistakes or reversing a posted voucher (cannot be deleted)',
  'Etter bokføringsloven kan et bokført bilag aldri slettes eller endres i ettertid, fordi hele revisjonssporet må bevares i fem år. Gjorde du en feil (feil beløp, dato, konto eller mva-kode), reverserer du bilaget med et motbilag som nuller det ut, og fører deretter et nytt, riktig bilag med kryssreferanse. På /kontantstrom/ velger du «Rett opp / reverser» på betalingen, på /leverandorfaktura/ og /manuelt-bilag/ klikker du «Reverser», og en utstedt salgsfaktura på /faktura/ må alltid rettes med kreditnota.':
    'Under the Norwegian Bookkeeping Act, a posted voucher can never be deleted or altered after the fact because the full audit trail must be preserved for five years. If you made a mistake (wrong amount, date, account, or VAT code), reverse the voucher with a contra-entry that zeroes it out, then post a new corrected voucher with a cross-reference. On /kontantstrom/ choose "Correct / reverse" on the payment, on /leverandorfaktura/ and /manuelt-bilag/ click "Reverse", and an issued sales invoice on /faktura/ must always be corrected with a credit note.',
  'Reverseringen bruker samme mva-kode med motsatt fortegn slik at mva-meldingen korrigeres automatisk.':
    'The reversal uses the same VAT code with the opposite sign so the VAT return is adjusted automatically.',
  'Bokføringsloven § 9 og § 13, bokføringsforskriften § 5-1 og § 5-2-8':
    'Bookkeeping Act §§ 9 and 13, Bookkeeping Regulations §§ 5-1 and 5-2-8',

  'Mva-oppgjør (betale eller få tilbake mva fra Skatteetaten)':
    'VAT settlement (paying VAT to or receiving a refund from Skatteetaten)',
  'Når en mva-termin er levert på /mva/, samles skyldig eller tilgode mva på 2740 Oppgjørskonto merverdiavgift. Selve bankbetalingen til eller utbetalingen fra Skatteetaten føres mot 2740 med kode 0 («Oppgjør av mva-melding til Skatteetaten» eller «Utbetaling av mva-melding fra Skatteetaten»). Dette er oppgjør av balansepost og er aldri en ny kostnad eller inntekt.':
    'Once a VAT return is submitted on /mva/, VAT payable or refundable is collected in 2740 VAT settlement account. The bank payment to or refund from Skatteetaten is posted against 2740 with code 0. This settles a balance-sheet item and is never a new expense or revenue.',
  'Ingen merverdiavgift (kode 0). Skal ikke inn i neste mva-melding.':
    'No VAT (code 0). Must not be included in the next VAT return.',
  'Bokføringsloven, NS 4102 konto 2740': 'Bookkeeping Act, NS 4102 account 2740',

  'Lån, nedbetaling (avdrag) og rentekostnader': 'Loans, principal repayments, and interest expense',
  'Opptak av bank- eller utstyrslån føres på 2220 Gjeld til kredittinstitusjoner (eller 2240 Pantelån / 2290 Annen langsiktig gjeld / 2380 Kortsiktig gjeld), aldri på 2400 Leverandørgjeld og aldri som inntekt. I ENK føres private lån skutt inn i foretaket mot 2060 Privatkonto / 2050 Annen egenkapital. Ved terminbeløp deles betalingen i avdrag på 2220 (reduserer gjeld, ikke kostnad), renter på 8150 Rentekostnad (skattefradrag) og termingebyr på 7770 Bank- og kortgebyr. Bruk /laan/ eller /kontantstrom/.':
    'Bank or equipment loan drawdowns are posted to 2220 Debt to financial institutions (or 2240 Mortgage loans / 2290 Other long-term debt / 2380 Short-term bank debt), never to 2400 Accounts payable and never as income. In an ENK, personal loans contributed into the business are posted against 2060 Owner drawings / 2050 Other equity. Each instalment is split into principal on 2220 (reduces debt, not an expense), interest on 8150 Interest expense (tax-deductible), and fees on 7770 Bank and card fees. Use /laan/ or /kontantstrom/.',
  'Ingen merverdiavgift (kode 0). Lån og renter er unntatt mva.':
    'No VAT (code 0). Loans and interest are exempt from VAT.',
  'Skatteloven § 6-40 (rentefradrag), mval. § 3-6':
    'Tax Act (Skatteloven) § 6-40 (interest deduction), VAT Act (mval.) § 3-6',

  'Periodisering av forskuddsbetalte kostnader og uopptjent inntekt':
    'Accruals of prepaid expenses and deferred revenue (periodisering)',
  'Når du betaler for en tjeneste som gjelder flere måneder eller går over et årsskifte (for eksempel årsforsikring, årslisens eller husleie for neste år), skal kostnaden fordeles på periodene den gjelder. Mva føres på fakturadato, mens nettokostnaden mellomlagres på 1700 Forskuddsbetalte kostnader (eller 2970 Uopptjent inntekt for forskuddsfakturert salg) og resultatføres månedlig på /periodisering/.':
    'When you pay for a service covering multiple months or crossing year-end (e.g. annual insurance, annual software licence, or next year’s rent), spread the cost across the periods it covers. VAT is booked on the invoice date, while the net amount sits on 1700 Prepaid expenses (or 2970 Deferred revenue for advance-billed sales) and is released monthly on /periodisering/.',
  'Mva fradragsføres eller innberettes i sin helhet på fakturadato (periodisering gjelder nettobeløpet).':
    'VAT is deducted or reported in full on the invoice date (accruals apply to the net amount).',
  'Regnskapsloven § 4-1 (opptjenings- og sammenstillingsprinsippet), skatteloven § 14-2':
    'Accounting Act § 4-1 (accrual and matching principles), Tax Act (Skatteloven) § 14-2',

  'Valutagevinst og valutatap (agio og disagio)': 'Foreign exchange gains and losses (FX)',
  'Når en faktura i utenlandsk valuta (for eksempel EUR eller USD) betales til en annen kurs enn på fakturadato, oppstår en kursdifferanse. Kursgevinst føres på 8060 Valutagevinst og kurstap på 8160 Valutatap. Begge er finansposter uten mva. Myntos beregner dette automatisk når du registrerer betaling på en valutafaktura.':
    'When a foreign-currency invoice (e.g. EUR or USD) is settled at a different exchange rate than on the invoice date, an FX difference arises. Gains are posted to 8060 Foreign exchange gain and losses to 8160 Foreign exchange loss. Both are finance items without VAT. Myntos calculates this automatically when you record payment on a foreign-currency invoice.',
  'Ingen merverdiavgift (kode 0). Finanspost som ikke skal i mva-meldingen.':
    'No VAT (code 0). Finance item excluded from the VAT return.',
  'Skatteloven § 14-5, regnskapsloven § 5-9': 'Tax Act (Skatteloven) § 14-5, Accounting Act § 5-9',

  'Renteinntekt på bankkonto': 'Bank account interest income',
  'Renter som godskrives på bedriftens bankkonto ved årsslutt (eller månedlig) føres på 8050 Renteinntekt med kode 0. Husk å avstemme mot årsoppgaven fra banken før årsavslutning.':
    'Interest credited to the company bank account at year-end (or monthly) is posted to 8050 Interest income with code 0. Remember to reconcile against the bank’s annual statement before year-end closing.',
  'Ingen merverdiavgift (kode 0). Finansinntekt er unntatt mva.':
    'No VAT (code 0). Financial income is exempt from VAT.',
  'Skatteloven § 5-20, mval. § 3-6': 'Tax Act (Skatteloven) § 5-20, VAT Act (mval.) § 3-6',

  'Forskudd fra kunde eller overbetalt faktura': 'Customer prepayment or overpaid invoice',
  'Penger en kunde betaler før du har levert varen eller tjenesten (eller når kunden betaler mer enn fakturabeløpet) er ikke inntekt ennå, men en kortsiktig gjeld til kunden på 2900 Forskudd fra kunder. Når du registrerer en overbetaling på /faktura/, bokfører Myntos overskytende beløp på 2900 automatisk.':
    'Money paid by a customer before delivery (or an overpayment beyond the invoice total) is not revenue yet, but a short-term liability to the customer on 2900 Customer prepayments. When you record an overpayment on /faktura/, Myntos posts the excess to 2900 automatically.',
  'Ingen mva på rent forskudd før faktura utstedes (kode 0).':
    'No VAT on a pure prepayment before an invoice is issued (code 0).',
  'Bokføringsforskriften § 5-2-6, regnskapsloven § 4-1':
    'Bookkeeping Regulations § 5-2-6, Accounting Act § 4-1',

  'Utlegg betalt privat av ansatt eller eier': 'Out-of-pocket expense paid by employee or owner',
  'Har en ansatt (eller eier i AS) lagt ut privat for en bedriftskostnad, føres utlegget på /reise/ (som debiterer riktig kostnadskonto og krediterer 2910 Gjeld til ansatte, og deretter utbetales fra 1920). I et ENK kan kostnader betalt med privat kort føres mot 2060 Privatkonto.':
    "If an employee (or owner in an AS) paid privately for a business expense, record the outlay on /reise/ (which debits the relevant expense account and credits 2910 Amounts owed to employees, then pays out from 1920). In an ENK, expenses paid with a personal card can be posted against 2060 Owner's private account.",
  'Mva følger den underliggende kvitteringen (husk at originalkvittering må vedlegges).':
    'VAT follows the underlying receipt (remember to attach the original receipt).',
  'Bokføringsforskriften § 5-5 (dokumentasjon av utlegg)':
    'Bookkeeping Regulations § 5-5 (documentation of expense outlays)',

  'Innbetaling av aksjekapital ved oppstart av AS':
    'Paying in share capital when starting an AS',
  'Når aksjonærene betaler inn aksjekapitalen (minimum 30 000 kr for AS) til selskapets bankkonto, er det innskutt egenkapital og ikke en inntekt. Føres ved debet 1920 Bankinnskudd og kredit 2000 Aksjekapital (via /inngaende-balanse/ eller /manuelt-bilag/). Registrer også aksjonærene i aksjeeierboken på /aksjonaer/.':
    'When shareholders pay in share capital (minimum NOK 30,000 for an AS) into the company bank account, it is paid-in equity, not revenue. Post as debit 1920 Bank deposits and credit 2000 Share capital (via /inngaende-balanse/ or /manuelt-bilag/). Also register the shareholders in the shareholder register on /aksjonaer/.',
  'Aksjeloven § 3-1 og § 2-18': 'Limited Liability Companies Act (Aksjeloven) §§ 3-1 and 2-18',

  'Inngående balanse (startverdier) ved oppstart med bankkontoer og egenkapital':
    'Opening balance (starting figures) with bank accounts and equity',
  'Startverdier (inngående balanse) ved oppstart i Myntos føres på /inngaende-balanse/, ikke som vanlig manuelt bilag. Før bankbeholdningen i debet på 1920 Bankinnskudd (brukskonto). Har foreningen eller bedriften også en sparekonto, opprett for eksempel 1921 Sparekonto på /kontoplan/, klikk «Merk som bankkonto», registrer begge kontonumrene på /organisasjon/#selskap og koble dem under /betalinger/ -> Kontoavstemming. Før motposten i kredit på egenkapital: 2050 Annen egenkapital for forening og stiftelse (2000 Aksjekapital / 2050 for AS, 2050 / 2060 for ENK), samt eventuell gjeld på riktige 2xxx-kontoer. Bruk aldri 1500 Kundefordringer eller 8xxx-kontoer som egenkapital.':
    'Enter starting figures (opening balance) on /inngaende-balanse/, not as an ordinary manual voucher. Debit bank funds to 1920 Bank deposits (operating account). If the association or business also has a savings account, create e.g. 1921 Savings account on /kontoplan/, click "Mark as bank account", register both bank account numbers under /organisasjon/#selskap, and link them under /betalinger/ -> Account reconciliation. Credit equity on 2050 Other equity for associations and foundations (2000 Share capital / 2050 for AS, 2050 / 2060 for ENK), plus any liabilities on the relevant 2xxx accounts. Never use 1500 Accounts receivable or 8xxx accounts for equity.',
  'Ingen mva-kode på inngående balanse (ubetalt mva fra tidligere år føres på 2740, ikke 2700 eller 2710).':
    'No VAT code on opening balances (unsettled VAT from prior years goes on 2740, not 2700 or 2710).',
  'Bokføringsloven § 4, regnskapsloven § 6-2':
    'Bookkeeping Act § 4, Accounting Act § 6-2',
  'Merk en konto som bankkonto': 'Mark an account as a bank account',
  'Se bedriftens kontoer etter NS 4102, legg til nye kontoer (for eksempel 1921 Sparekonto), merk ekstra bankkontoer med «Merk som bankkonto», deaktiver ubrukte kontoer og velg riktig post i næringsspesifikasjonen for hvert år.':
    "View the company's NS 4102 accounts, add new accounts (for example 1921 Savings account), mark additional bank accounts with \"Mark as bank account\", deactivate unused accounts, and choose the right tax-return mapping for each year.",
  'Legg inn startverdier og startbalanse fra forrige regnskapsår eller forrige program (inkludert brukskonto, sparekonto og egenkapital), enten manuelt, fra saldobalanse eller fra en SAF-T-fil.':
    'Enter starting values and opening balances from the prior financial year or previous program (including operating account, savings account, and equity), manually, from a trial balance, or from a SAF-T file.',

  'Salg eller utrangering av driftsmiddel (utstyr, bil, maskin)':
    'Sale or disposal of a fixed asset (equipment, vehicle, machinery)',
  'Selger du utstyr som tidligere er aktivert på balansen (for eksempel på 1250 eller 1280), er salgssummen ikke vanlig salgsinntekt på 3000. Registrer salget direkte på driftsmidlet under /anlegg/, så reduseres saldoen (og eventuell gevinst/tap håndteres på 3880/7880). Husk at salg av brukt driftsmiddel fra mva-pliktig virksomhet normalt har 25 % mva (unntatt personbil uten tidligere mva-fradrag).':
    'If you sell equipment previously capitalised on the balance sheet (e.g. on 1250 or 1280), the proceeds are not ordinary sales revenue on 3000. Record the sale directly on the asset under /anlegg/ to reduce the depreciation pool (gains/losses are handled on 3880/7880). Selling a used asset from a VAT-liable business normally carries 25% VAT (except passenger cars where no input VAT was deducted).',
  '25 % utgående mva (kode 3) på brukt utstyr. Kode 6 (unntatt) ved salg av personbil uten fradragsrett.':
    '25% output VAT (code 3) on used equipment. Code 6 (exempt) when selling a passenger car without prior VAT deduction.',
  'Skatteloven § 14-44, mval. § 3-19': 'Tax Act (Skatteloven) § 14-44, VAT Act (mval.) § 3-19',

  'Reparasjon og vedlikehold av utstyr, maskiner og PC':
    'Repair and maintenance of equipment, machinery, and PCs',
  'Reparasjon av PC, mobil, maskiner, verktøy eller inventar føres direkte som kostnad på 6620 Reparasjon og vedlikehold av utstyr (eller 6500 / 6810). Det krever ikke aktivering så lenge reparasjonen bare setter utstyret tilbake i vanlig stand.':
    'Repairs to PCs, phones, machinery, tools, or fixtures are expensed directly on 6620 Repair and maintenance of equipment (or 6500 / 6810). Capitalisation is not required as long as the repair merely restores normal working condition.',
  'Skatteloven § 6-11, mval. § 8-1': 'Tax Act (Skatteloven) § 6-11, VAT Act (mval.) § 8-1',

  'Landbruk: melkeoppgjør, slakteoppgjør og produksjonstilskudd':
    'Agriculture: dairy settlements, slaughterhouse settlements, and production subsidies',
  'Slå på landbrukstillegg på /kontoplan/ for å få NIBIOs kontoer og riktige satser. Melk til meieri (3071), slaktedyr (3041) og korn (3001) har 25 % mva (ikke 15 %), fordi råvarene først blir næringsmidler etter foredling. Oppgjøret fra Tine eller Nortura er salgsdokumentet ditt, og trekk på oppgjøret føres som egne linjer. Produksjonstilskudd (3410-3490) er uten mva og inntektsføres i utbetalingsåret.':
    'Enable the farming module on /kontoplan/ to activate NIBIO accounts and rates. Milk delivered to a dairy (3071), slaughter livestock (3041), and grain (3001) carry 25% VAT (not 15%) because raw agricultural inputs become foodstuffs only after processing. The settlement note from Tine or Nortura serves as your sales document, and deductions on the settlement are booked on separate lines. Production subsidies (3410–3490) carry no VAT and are recognised as income in the year paid out.',
  '25 % utgående mva (kode 3) på melk, slakt og korn. 15 % (kode 31) på poteter, grønnsaker og egg. Tilskudd: kode 0.':
    '25% output VAT (code 3) on milk, slaughter livestock, and grain. 15% (code 31) on potatoes, vegetables, and eggs. Subsidies: code 0.',
  'Merverdiavgiftshåndboken M-5-2.4, bokføringsforskriften § 5-2-1':
    'VAT Handbook M-5-2.4, Bookkeeping Regulations § 5-2-1',

  'Kontormøbler, stol, skrivebord og innredning under 30 000 kr':
    'Office furniture, chairs, desks, and fittings under NOK 30,000',
  'Kontormøbler og innredning som koster under 30 000 kr per enhet (ekskl. mva ved fradragsrett) kostnadsføres direkte på 6540 Inventar (eller 6500 Verktøy og inventar). Koster et samlet møbel- eller innredningskjøp som hører sammen 30 000 kr eller mer med levetid minst 3 år, skal det aktiveres på 1250.':
    'Office furniture and fittings costing under NOK 30,000 per item (excl. deductible VAT) are expensed directly to 6540 Furniture and fixtures (or 6500 Tools, fixtures, and equipment). If an integrated furniture or fit-out purchase costs NOK 30,000 or more with a useful life of at least 3 years, capitalise it on 1250.',
  'Skatteloven § 14-40, mval. § 8-1': 'Tax Act (Skatteloven) § 14-40, VAT Act (mval.) § 8-1',

  // --- All 41 Regnskapsordbok glossary entries (shared with /ordbok/*) ---
  ...GLOSSARY_SHARED_EXACT,

  // --- Help article titles: mixed Norwegian/KI/e-mail terms translated into clean English ---
  'Confirm your e-mail address': 'Confirm your email address',
  'Move to Myntos from DNB Regnskap, SpareBank 1, Visma or another program':
    'Move to Myntos from DNB Regnskap, SpareBank 1, Visma, or another program',
  'Keep agreements and other documents in the document archive':
    'Keep agreements and other documents in the document archive',
  'Manage association members, gifts and momskompensasjon':
    'Manage association members, gifts, and VAT compensation (momskompensasjon)',
  'Manage contracts, leases and HMS checklists':
    'Manage contracts, leases, and HSE (HMS) checklists',
  'Use Kontohjelp, the accounting glossary and contextual page help':
    'Use Account Help (Kontohjelp), the accounting glossary, and contextual page help',
  'Use quick search (Ctrl+K / Cmd+K) and the Mer menu to jump anywhere':
    'Use quick search (Ctrl+K / Cmd+K) and the More menu to jump anywhere',
  'Book equipment under and over 30 000 kr (expense vs. fixed asset)':
    'Book equipment under and over NOK 30,000 (expense vs. fixed asset)',
  'Put a payment on an avdeling or prosjekt':
    'Put a payment on a department (avdeling) or project (prosjekt)',
  'Keep a kjørebok for an ENK': 'Keep a mileage log (kjørebok) for an ENK',
  'Understand Resultatregnskap and Balanse on the Regnskap page':
    'Understand Income statement (Resultatregnskap) and Balance sheet (Balanse) on the Financial reports page',
  'Delete stored KI analysis data': 'Delete stored AI analysis data',
  'Correct what KI read from a document': 'Correct what AI read from a document',
  'Dismiss a finding': 'Dismiss a finding',
  'Run a deep analysis of a period': 'Run a deep analysis of a period',
  'Run the KI-revisor review of a period': 'Run the AI auditor review of a period',
  "Let KI fill in the invoice from the customer's e-mail":
    "Let AI fill in the invoice from the customer's email",
  'Let KI write the lines': 'Let AI write the lines',
  'Receive invoices by e-mail': 'Receive invoices by email',
  'Run mass invoicing, automatic purring plans, and inkasso export':
    'Run mass invoicing, automatic payment reminder (purring) plans, and debt collection (inkasso) export',
  'Send a payment reminder or inkassovarsel':
    'Send a payment reminder or debt collection notice (inkassovarsel)',
  'Share an invoice or quote through the customer portal, download a pakkseddel, or send by EEA email':
    'Share an invoice or quote through the customer portal, download a packing slip (pakkseddel), or send by EEA email',
  'Track project profitability, WIP, and fixed-price a-konto invoicing':
    'Track project profitability, WIP, and fixed-price on-account (a-konto) invoicing',
  "Correct a customer's or supplier's orgnr or address":
    "Correct a customer's or supplier's org. no. or address",
  'Send the MVA-melding': 'Send the VAT return (MVA-melding)',
  'Set VAT registration start and end dates (mva-registrert fra / til og med)':
    'Set VAT registration start and end dates (VAT-registered from / through)',
  'Enter the opening saldi from the previous program':
    'Enter the opening balances from the previous program',
  'Import a saldobalanse': 'Import a trial balance (saldobalanse)',
  'Set up linear accounting depreciation vs. tax saldo depreciation':
    'Set up linear accounting depreciation vs. declining-balance (saldo) tax depreciation',
  'Manage owned securities and tax formue values':
    'Manage owned securities and wealth tax (formue) values',
  'Manage owned securities, brokerage accounts (1960), and tax formue values':
    'Manage owned securities, brokerage accounts (1960), and tax wealth (formue) values',
  'Report AS dividends in Aksjonærregisteroppgaven (RF-1086)':
    'Report AS dividends in the shareholder register statement (RF-1086)',
  'Download annual Sammenstillingsoppgave for employees':
    'Download annual income summary (Sammenstillingsoppgave) for employees',
  'Generate and export a NAV Inntektsmelding':
    'Generate and export a NAV income report (Inntektsmelding)',
  'Understand feriepenger and June holiday pay settlement':
    'Understand holiday pay (feriepenger) and June holiday pay settlement',
  'Use the employee self-service portal (Min lønn)':
    'Use the employee self-service portal (My Pay / Min lønn)',
  "Change an account's post in the næringsspesifikasjon":
    "Change an account's line item in the business specification (næringsspesifikasjon)",
  'See the result per avdeling or prosjekt':
    'See the result per department (avdeling) or project (prosjekt)',
  'Set up avdelinger and prosjekter':
    'Set up departments (avdelinger) and projects (prosjekter)',
  'Switch off or delete an avdeling': 'Switch off or delete a department (avdeling)',
  "Set up driftsgrener from NIBIO's list": "Set up farm branches (driftsgrener) from NIBIO's list",
  'Set up jordbrukskonto, tømmerkonto and jordbruksfradrag':
    'Set up farm income equalisation (jordbrukskonto), timber account (tømmerkonto), and farming deduction (jordbruksfradrag)',
  'Attach files to an invoice (vedlegg in EHF and PDF)':
    'Attach files to an invoice (attachments in EHF and PDF)',
  'Connect a shared company email mailbox for Myntos KI':
    'Connect a shared company email mailbox for Myntos AI',
  'Ask Myntos KI anything about your books': 'Ask Myntos AI anything about your books',
  'Buy a KI plan for a company': 'Buy an AI plan for a company',
  'Choose the KI level, and add a picture to a KI box':
    'Choose the AI level, and add a picture to an AI box',
  'Configure your own AI backend (Egen KI-backend)': 'Configure your own AI backend',
  'Create invoice drafts, quotes, and vouchers from KI chat':
    'Create invoice drafts, quotes, and vouchers from AI chat',
  "Turn Myntos's KI on or off": "Turn Myntos's AI on or off",
  "What Myntos's own KI does": "What Myntos's own AI does",
  'Change your name or e-mail address': 'Change your name or email address',
  'Switch from BankID to e-mail and password': 'Switch from BankID to email and password',

  // --- Help article titles already authored in clean English (explicit identity entries) ---
  'Adjust feriepenger accruals for the year': 'Adjust feriepenger accruals for the year',
  'Change language between Norwegian and English':
    'Change language between Norwegian and English',
  'Change the date of an issued invoice': 'Change the date of an issued invoice',
  'Change the due date of an unpaid invoice': 'Change the due date of an unpaid invoice',
  'Change the first financial year': 'Change the first financial year',
  'Copy an existing invoice as a template': 'Copy an existing invoice as a template',
  'Fetch or enter an employee tax card (skattekort) and voluntary extra withholding':
    'Fetch or enter an employee tax card (skattekort) and voluntary extra withholding',
  'Import payments from Excel': 'Import payments from Excel',
  'View and download an invoice': 'View and download an invoice',
  'Move VAT between termins and report pre-registration turnover on code 6':
    'Move VAT between termins and report pre-registration turnover on code 6',
  'Read or archive the data processing agreement (GDPR Art. 28)':
    'Read or archive the data processing agreement (GDPR Art. 28)',
  'Self-host Myntos on your own server': 'Self-host Myntos on your own server',
  "Accept an invitation to someone's books": "Accept an invitation to someone's books",
  'After setting up the books, what to do next': 'After setting up the books, what to do next',
  'Create a Myntos account': 'Create a Myntos account',
  'Move from Conta to Myntos': 'Move from Conta to Myntos',
  'Move from Fiken to Myntos': 'Move from Fiken to Myntos',
  'Move from PowerOffice Go to Myntos': 'Move from PowerOffice Go to Myntos',
  'Move from Tripletex to Myntos': 'Move from Tripletex to Myntos',
  'Move your books to Myntos from another program':
    'Move your books to Myntos from another program',
  'Reset a forgotten password': 'Reset a forgotten password',
  'Set up the books for your company': 'Set up the books for your company',
  'Sign in to Myntos': 'Sign in to Myntos',
  'Sign up with BankID': 'Sign up with BankID',
  'Check claims and payments with Skatteetaten': 'Check claims and payments with Skatteetaten',
  'Find the pages that are not in the menu': 'Find the pages that are not in the menu',
  'Read messages and receipts from Altinn': 'Read messages and receipts from Altinn',
  'Read the overview': 'Read the overview',
  'See why the overview is empty': 'See why the overview is empty',
  'See your deadlines': 'See your deadlines',
  'Subscribe to deadlines in your calendar (.ics)':
    'Subscribe to deadlines in your calendar (.ics)',
  'Switch to another company': 'Switch to another company',
  'Answer the questions about a receipt': 'Answer the questions about a receipt',
  'Attach a receipt to a payment already registered':
    'Attach a receipt to a payment already registered',
  'Book a daily cash settlement (Z-report)': 'Book a daily cash settlement (Z-report)',
  'Book an owner outlay, private withdrawal, or private deposit (AS vs. ENK)':
    'Book an owner outlay, private withdrawal, or private deposit (AS vs. ENK)',
  'Book foreign software subscriptions and reverse-charge VAT':
    'Book foreign software subscriptions and reverse-charge VAT',
  'Book home office costs (AS vs. ENK)': 'Book home office costs (AS vs. ENK)',
  'Book overtime meals, internal meetings, and client representation':
    'Book overtime meals, internal meetings, and client representation',
  'Book Vipps, Stripe, and Klarna payouts and payment fees':
    'Book Vipps, Stripe, and Klarna payouts and payment fees',
  'Choose what a payment was for': 'Choose what a payment was for',
  'Correct a payment': 'Correct a payment',
  'Delete a payment': 'Delete a payment',
  'Describe what a payment was for': 'Describe what a payment was for',
  'Import a payment-service settlement (Vipps, Stripe, Klarna, Zettle, SumUp, Shopify)':
    'Import a payment-service settlement (Vipps, Stripe, Klarna, Zettle, SumUp, Shopify)',
  'Read the payment register': 'Read the payment register',
  'Reconcile corporate credit cards and track missing receipts':
    'Reconcile corporate credit cards and track missing receipts',
  'Record a payment from a receipt': 'Record a payment from a receipt',
  'Record a payment in a foreign currency': 'Record a payment in a foreign currency',
  'Record a payment without a receipt': 'Record a payment without a receipt',
  'Reverse a payment': 'Reverse a payment',
  'See the documents for a payment': 'See the documents for a payment',
  'See who recorded a payment': 'See who recorded a payment',
  'Split a payment into several lines': 'Split a payment into several lines',
  'Take a photo of a receipt': 'Take a photo of a receipt',
  'Understand the figures beside the register': 'Understand the figures beside the register',
  'Approve, book, and pay out a travel claim': 'Approve, book, and pay out a travel claim',
  'Claim foreign per diem (utenlandsdiett), FX outlays, and AutoPASS tolls':
    'Claim foreign per diem (utenlandsdiett), FX outlays, and AutoPASS tolls',
  'Claim mileage allowance (kilometergodtgjørelse)':
    'Claim mileage allowance (kilometergodtgjørelse)',
  'Claim per diem (diett) and meal deductions on business travel':
    'Claim per diem (diett) and meal deductions on business travel',
  'Record an employee expense outlay (utlegg) with receipt':
    'Record an employee expense outlay (utlegg) with receipt',
  'Record travel claims and expenses': 'Record travel claims and expenses',
  'Correct a posted voucher across journals': 'Correct a posted voucher across journals',
  'Inspect an account ledger (hovedbok)': 'Inspect an account ledger (hovedbok)',
  'Search and filter the voucher archive (Bilag)': 'Search and filter the voucher archive (Bilag)',
  'See every voucher in the books': 'See every voucher in the books',
  'See what went in and out of the bank': 'See what went in and out of the bank',
  'Understand voucher journals (bilagsserier) and numbering':
    'Understand voucher journals (bilagsserier) and numbering',
  'Calculate climate emissions and export VSME report':
    'Calculate climate emissions and export VSME report',
  'Check customer and supplier open items': 'Check customer and supplier open items',
  'Consolidate a corporate group and calculate advanced tax':
    'Consolidate a corporate group and calculate advanced tax',
  'Create and compare a budget': 'Create and compare a budget',
  'Create budget scenarios, department budgets, and balance or liquidity budgets':
    'Create budget scenarios, department budgets, and balance or liquidity budgets',
  'Export budget and variance reports to PDF or Excel CSV':
    'Export budget and variance reports to PDF or Excel CSV',
  'Export the trial balance and general ledger': 'Export the trial balance and general ledger',
  'Export the VAT specification': 'Export the VAT specification',
  'Find what is behind a figure in the accounts': 'Find what is behind a figure in the accounts',
  'Interpret the 90-day cash flow forecast': 'Interpret the 90-day cash flow forecast',
  'See the accounts for every year': 'See the accounts for every year',
  'See your cash flow forecast': 'See your cash flow forecast',
  "Seed a budget from last year's accounts": "Seed a budget from last year's accounts",
  'See income and costs, and ask what you spent': 'See income and costs, and ask what you spent',
  'Add a company logo to invoices and the company selector':
    'Add a company logo to invoices and the company selector',
  'Apply line discounts and document discounts on invoices and quotes':
    'Apply line discounts and document discounts on invoices and quotes',
  'Approve or reject a supplier invoice or travel claim (attestering)':
    'Approve or reject a supplier invoice or travel claim (attestering)',
  'Bill project expenses and markup to a customer':
    'Bill project expenses and markup to a customer',
  'Book a foreign-currency supplier invoice and run year-end FX revaluation':
    'Book a foreign-currency supplier invoice and run year-end FX revaluation',
  'Change a draft invoice': 'Change a draft invoice',
  'Choose the account an invoice is paid to': 'Choose the account an invoice is paid to',
  'Choose the VAT rate on a line': 'Choose the VAT rate on a line',
  'Choose who the invoice is to': 'Choose who the invoice is to',
  'Configure automatic invoice posting and EHF line coding':
    'Configure automatic invoice posting and EHF line coding',
  'Configure email invoice inbox security and approved senders':
    'Configure email invoice inbox security and approved senders',
  'Convert a quote to an invoice': 'Convert a quote to an invoice',
  'Copy the lines from a previous invoice': 'Copy the lines from a previous invoice',
  'Correct an issued invoice': 'Correct an issued invoice',
  'Create and send a quote or order confirmation': 'Create and send a quote or order confirmation',
  'Credit an invoice': 'Credit an invoice',
  'Delete a draft invoice': 'Delete a draft invoice',
  'Download an invoice': 'Download an invoice',
  'Fix an invoice that cannot be issued': 'Fix an invoice that cannot be issued',
  'Handle cross-border suppliers, freelancers, and foreign customers':
    'Handle cross-border suppliers, freelancers, and foreign customers',
  'How invoice numbers work': 'How invoice numbers work',
  'Invoice in a foreign currency': 'Invoice in a foreign currency',
  'Issue an invoice': 'Issue an invoice',
  'Issue an invoice or quote in English': 'Issue an invoice or quote in English',
  'Manage inventory, purchase orders, and stocktaking':
    'Manage inventory, purchase orders, and stocktaking',
  'Manage products and services': 'Manage products and services',
  'Pay a supplier invoice': 'Pay a supplier invoice',
  'Receive and book an e-invoice (EHF)': 'Receive and book an e-invoice (EHF)',
  'Record a supplier credit note': 'Record a supplier credit note',
  'Record and apply a supplier prepayment': 'Record and apply a supplier prepayment',
  'Refund a credit note': 'Refund a credit note',
  'Register a payment on an invoice': 'Register a payment on an invoice',
  'Register a supplier invoice': 'Register a supplier invoice',
  'Reverse a supplier invoice': 'Reverse a supplier invoice',
  'Send an invoice to the customer': 'Send an invoice to the customer',
  'Set up and use approval flows (attestering)': 'Set up and use approval flows (attestering)',
  'Set up recurring invoices': 'Set up recurring invoices',
  'Track time, projects and bill unbilled hours': 'Track time, projects and bill unbilled hours',
  'Use a KID on an invoice': 'Use a KID on an invoice',
  'Write off an unpaid invoice (tap på fordring)': 'Write off an unpaid invoice (tap på fordring)',
  'Add a customer': 'Add a customer',
  'Add a supplier': 'Add a supplier',
  'Check supplier and customer VAT registration and bankruptcy status in Brreg':
    'Check supplier and customer VAT registration and bankruptcy status in Brreg',
  'Delete a customer or supplier': 'Delete a customer or supplier',
  'Manage CRM contacts and sales pipeline': 'Manage CRM contacts and sales pipeline',
  'Rename a customer or supplier': 'Rename a customer or supplier',
  'See your customers and suppliers': 'See your customers and suppliers',
  'Connect your bank with Open Banking (PSD2)': 'Connect your bank with Open Banking (PSD2)',
  'Download an imported bank statement': 'Download an imported bank statement',
  'Export an ISO 20022 pain.001 payment file': 'Export an ISO 20022 pain.001 payment file',
  'Handle an invoice payment in the bank': 'Handle an invoice payment in the bank',
  'Import a bank statement': 'Import a bank statement',
  'Import OCR Giro and camt.054 KID payments': 'Import OCR Giro and camt.054 KID payments',
  'Set up an OCR agreement (KID) with your bank':
    'Set up an OCR agreement (KID) with your bank',
  'Match a bank line to a voucher': 'Match a bank line to a voucher',
  'Match one bank line to multiple invoices': 'Match one bank line to multiple invoices',
  'Pay a supplier invoice from a bank line': 'Pay a supplier invoice from a bank line',
  'Pay bills, payroll, VAT and taxes via PSD2': 'Pay bills, payroll, VAT and taxes via PSD2',
  'Post a voucher for a bank line': 'Post a voucher for a bank line',
  'Remove a bank match': 'Remove a bank match',
  'Set up bank rules and confirm posting suggestions':
    'Set up bank rules and confirm posting suggestions',
  'Split a bank line into a composite entry': 'Split a bank line into a composite entry',
  'Understand the bank reconciliation': 'Understand the bank reconciliation',
  'Undo a voucher posted from a bank line': 'Undo a voucher posted from a bank line',
  'Adjust the VAT deduction on a capital good': 'Adjust the VAT deduction on a capital good',
  'Book customs declarations, proportional VAT and fishing settlements':
    'Book customs declarations, proportional VAT and fishing settlements',
  'Change the VAT period or category': 'Change the VAT period or category',
  'Check the VAT return with Skatteetaten': 'Check the VAT return with Skatteetaten',
  'Check VAT reconciliation and deviations before filing':
    'Check VAT reconciliation and deviations before filing',
  'Claim back VAT on a customer who never paid': 'Claim back VAT on a customer who never paid',
  'Correct a VAT return already sent': 'Correct a VAT return already sent',
  'File the VAT return by uploading the XML': 'File the VAT return by uploading the XML',
  'File two VAT returns (a farm with other business)':
    'File two VAT returns (a farm with other business)',
  'Find out why the VAT return cannot be sent': 'Find out why the VAT return cannot be sent',
  'Find the VAT deadline': 'Find the VAT deadline',
  'Fix a VAT return Skatteetaten would reject': 'Fix a VAT return Skatteetaten would reject',
  'Get the receipt and payment details': 'Get the receipt and payment details',
  'Handle a submission that stopped partway': 'Handle a submission that stopped partway',
  'Let an AI prepare the VAT return': 'Let an AI prepare the VAT return',
  'Log in with ID-porten to file the VAT return': 'Log in with ID-porten to file the VAT return',
  'Mark a VAT period as filed from another program':
    'Mark a VAT period as filed from another program',
  'Record private use (uttak)': 'Record private use (uttak)',
  'Record the VAT payment or refund': 'Record the VAT payment or refund',
  'Repay the VAT deduction on a car or property': 'Repay the VAT deduction on a car or property',
  'Reverse a VAT adjustment': 'Reverse a VAT adjustment',
  'See what is owed for a VAT period': 'See what is owed for a VAT period',
  'Understand the VAT settlement voucher': 'Understand the VAT settlement voucher',
  'Book a loan drawdown, expansions, repayments, and interest':
    'Book a loan drawdown, expansions, repayments, and interest',
  'Book advance tax (forskuddsskatt) and final tax settlement (skatteoppgjør)':
    'Book advance tax (forskuddsskatt) and final tax settlement (skatteoppgjør)',
  'Bring the documents behind the vouchers over from Tripletex':
    'Bring the documents behind the vouchers over from Tripletex',
  "Bring your books over from the previous program's SAF-T files":
    "Bring your books over from the previous program's SAF-T files",
  'Close a financial year': 'Close a financial year',
  'Compare Myntos with the previous program': 'Compare Myntos with the previous program',
  'Correct a manual voucher': 'Correct a manual voucher',
  'Correct an opening balance': 'Correct an opening balance',
  "Correct or reverse the year's depreciation": "Correct or reverse the year's depreciation",
  'Decide whether you need an opening balance': 'Decide whether you need an opening balance',
  'Download the auditor documentation package (avstemmingspakke ZIP)':
    'Download the auditor documentation package (avstemmingspakke ZIP)',
  'End the books when the company is dissolved': 'End the books when the company is dissolved',
  'Enter an opening balance': 'Enter an opening balance',
  'Enter the tax when closing a year': 'Enter the tax when closing a year',
  "Find the documents from Fiken's complete export":
    "Find the documents from Fiken's complete export",
  'Fix a year that will not close': 'Fix a year that will not close',
  'Import the opening balance from a SAF-T file': 'Import the opening balance from a SAF-T file',
  'Lock and unlock a month (periodelås)': 'Lock and unlock a month (periodelås)',
  'Make the year-end adjustments': 'Make the year-end adjustments',
  'Manage loans, amortization schedules and AS dividends':
    'Manage loans, amortization schedules and AS dividends',
  'Post a manual voucher': 'Post a manual voucher',
  "Post the year's depreciation": "Post the year's depreciation",
  'Post, cancel or reverse an accrual schedule': 'Post, cancel or reverse an accrual schedule',
  'Reconcile accounts and book tax settlement': 'Reconcile accounts and book tax settlement',
  'Record and pay out AS dividends (8920, 2800, 1920)':
    'Record and pay out AS dividends (8920, 2800, 1920)',
  'Record that a fixed asset was sold or scrapped':
    'Record that a fixed asset was sold or scrapped',
  'Register a fixed asset': 'Register a fixed asset',
  'Reopen a financial year': 'Reopen a financial year',
  'Reverse a manual voucher': 'Reverse a manual voucher',
  'Reverse an opening balance': 'Reverse an opening balance',
  'Review an opening balance': 'Review an opening balance',
  'Split customers and suppliers in the opening balance':
    'Split customers and suppliers in the opening balance',
  'Spread a cost or income over months (periodisering)':
    'Spread a cost or income over months (periodisering)',
  'View and export the event log (hendelseslogg)':
    'View and export the event log (hendelseslogg)',
  'What closing a year locks': 'What closing a year locks',
  'Wind up an AS, run standalone year-end or migrate data':
    'Wind up an AS, run standalone year-end or migrate data',
  'Check the tax return with Skatteetaten': 'Check the tax return with Skatteetaten',
  'File the tax return when the company is dissolved':
    'File the tax return when the company is dissolved',
  'Fix a tax return that cannot be checked': 'Fix a tax return that cannot be checked',
  "Get Skatteetaten's answer to the tax return": "Get Skatteetaten's answer to the tax return",
  'See what the tax return will say': 'See what the tax return will say',
  'Send the tax return': 'Send the tax return',
  'What the tax return from Myntos leaves out': 'What the tax return from Myntos leaves out',
  'File the shareholder register statement (RF-1086)':
    'File the shareholder register statement (RF-1086)',
  'Fix RF-1086 validation errors before filing': 'Fix RF-1086 validation errors before filing',
  "Import last year's shareholder statement from Skatteetaten (prefill)":
    "Import last year's shareholder statement from Skatteetaten (prefill)",
  'Keep the shareholder register (aksjeeierbok)': 'Keep the shareholder register (aksjeeierbok)',
  'Record share transfers and capital changes in the shareholder register':
    'Record share transfers and capital changes in the shareholder register',
  'Set up an Altinn system user (systembruker)': 'Set up an Altinn system user (systembruker)',
  'Check annual accounts and prior-year figures before filing':
    'Check annual accounts and prior-year figures before filing',
  'Download board and general assembly minutes': 'Download board and general assembly minutes',
  'Fix annual accounts filing errors': 'Fix annual accounts filing errors',
  'Prepare and file annual accounts (årsregnskap)':
    'Prepare and file annual accounts (årsregnskap)',
  'Understand annual accounts deadlines and late fees':
    'Understand annual accounts deadlines and late fees',
  'Write mandatory notes for annual accounts (noter)':
    'Write mandatory notes for annual accounts (noter)',
  'Add overtime, bonuses, and variable lines to payroll':
    'Add overtime, bonuses, and variable lines to payroll',
  'Configure benefits, garnishments, custom pay codes, and portal links':
    'Configure benefits, garnishments, custom pay codes, and portal links',
  'Fetch or enter an employee tax card (skattekort)':
    'Fetch or enter an employee tax card (skattekort)',
  'Manage HR contracts, onboarding, certificates, and equipment':
    'Manage HR contracts, onboarding, certificates, and equipment',
  'Manage vacation balances, absences, and sick-leave follow-ups':
    'Manage vacation balances, absences, and sick-leave follow-ups',
  'Pay tax withholding (forskuddstrekk) and AGA from A03':
    'Pay tax withholding (forskuddstrekk) and AGA from A03',
  'Record NAV sick-pay and parental-leave refunds':
    'Record NAV sick-pay and parental-leave refunds',
  'Reverse or correct a posted payroll run': 'Reverse or correct a posted payroll run',
  'Run monthly payroll and download payslips': 'Run monthly payroll and download payslips',
  'Schedule shifts and plan consultancy capacity': 'Schedule shifts and plan consultancy capacity',
  'Set AGA zone and employer contributions (arbeidsgiveravgift)':
    'Set AGA zone and employer contributions (arbeidsgiveravgift)',
  'Set up payroll, employees, tax cards and employments':
    'Set up payroll, employees, tax cards and employments',
  'Submit A-melding, check A03 payment info, and reconcile A07':
    'Submit A-melding, check A03 payment info, and reconcile A07',
  'Submit, approve, and transfer employee timesheets to payroll':
    'Submit, approve, and transfer employee timesheets to payroll',
  'Add an account': 'Add an account',
  'Deactivate or reactivate an account': 'Deactivate or reactivate an account',
  'Delete an account': 'Delete an account',
  'Mark an account as a bank account': 'Mark an account as a bank account',
  'Rename an account': 'Rename an account',
  'Understand the chart of accounts': 'Understand the chart of accounts',
  'Who can change the chart of accounts': 'Who can change the chart of accounts',
  'Book a settlement from the dairy or slaughterhouse':
    'Book a settlement from the dairy or slaughterhouse',
  'Book production subsidies': 'Book production subsidies',
  'Choose the VAT for farm sales': 'Choose the VAT for farm sales',
  'Correct the livestock count': 'Correct the livestock count',
  'Count livestock and stock at year end': 'Count livestock and stock at year end',
  'Record private withdrawals from the farm': 'Record private withdrawals from the farm',
  'Turn on farming': 'Turn on farming',
  'Check a SAF-T file': 'Check a SAF-T file',
  'Choose a SAF-T version': 'Choose a SAF-T version',
  'Download a complete export (ZIP)': 'Download a complete export (ZIP)',
  'Export a SAF-T file': 'Export a SAF-T file',
  'Move your books to another program': 'Move your books to another program',
  'Notify Skatteetaten about EEA storage (§ 7-5)':
    'Notify Skatteetaten about EEA storage (§ 7-5)',
  'Send SAF-T to Skatteetaten': 'Send SAF-T to Skatteetaten',
  'What SAF-T is for': 'What SAF-T is for',
  'Add a bank account': 'Add a bank account',
  'Add another company': 'Add another company',
  "Change someone's role": "Change someone's role",
  'Change the main account': 'Change the main account',
  'Confirm the company (ID-porten or Altinn system user)':
    'Confirm the company (ID-porten or Altinn system user)',
  'Confirm the company with ID-porten': 'Confirm the company with ID-porten',
  'Correct a bank account number': 'Correct a bank account number',
  'Correct the organisation number': 'Correct the organisation number',
  'Delete a company': 'Delete a company',
  "Edit the company's details": "Edit the company's details",
  'Fetch the company from Enhetsregisteret again':
    'Fetch the company from Enhetsregisteret again',
  'Give up your access': 'Give up your access',
  'Import clients from Altinn': 'Import clients from Altinn',
  'Invite a board member': 'Invite a board member',
  'Invite a colleague': 'Invite a colleague',
  'Invite an auditor (revisor)': 'Invite an auditor (revisor)',
  'Link your ID-porten login': 'Link your ID-porten login',
  'Manage bureau AML/KYC, engagement letters, quality checklists and 2FA policy':
    'Manage bureau AML/KYC, engagement letters, quality checklists and 2FA policy',
  'Read the board list and its access marks': 'Read the board list and its access marks',
  'Register for e-invoicing': 'Register for e-invoicing',
  'Register for e-invoicing (EHF over Peppol)': 'Register for e-invoicing (EHF over Peppol)',
  'Remove a bank account': 'Remove a bank account',
  'Remove a member': 'Remove a member',
  'Roles and what each may do': 'Roles and what each may do',
  'See all clients in one view': 'See all clients in one view',
  'See what is registered about the company': 'See what is registered about the company',
  'Send an invitation again': 'Send an invitation again',
  'Set the VAT registration': 'Set the VAT registration',
  'Share data to improve Myntos': 'Share data to improve Myntos',
  'Withdraw an invitation': 'Withdraw an invitation',
  'Approve what an AI asks to do': 'Approve what an AI asks to do',
  'Choose what an AI may do on its own': 'Choose what an AI may do on its own',
  'Configure outbound webhooks': 'Configure outbound webhooks',
  'Connect OAuth 2.1 clients, Remote MCP Server and developer sandboxes':
    'Connect OAuth 2.1 clients, Remote MCP Server and developer sandboxes',
  'Connect your own program or script': 'Connect your own program or script',
  'Decline what an AI asks to do': 'Decline what an AI asks to do',
  'File what your AI prepared': 'File what your AI prepared',
  'Invite an AI to work in the books': 'Invite an AI to work in the books',
  'Make an integration key for a server': 'Make an integration key for a server',
  "See and stop an AI's key": "See and stop an AI's key",
  'Self-host an AI model for Myntos': 'Self-host an AI model for Myntos',
  'Stop an integration key': 'Stop an integration key',
  'Turn off keys for the company': 'Turn off keys for the company',
  'Use Myntos LLM documentation and AI support': 'Use Myntos LLM documentation and AI support',
  'Use the Myntos API and developer portal': 'Use the Myntos API and developer portal',
  "What an AI's key can never do": "What an AI's key can never do",
  "When an AI's key stops working": "When an AI's key stops working",
  'Where the books go when an AI reads them': 'Where the books go when an AI reads them',
  'Change or set your password': 'Change or set your password',
  'Delete your account': 'Delete your account',
  'Link Google or Microsoft to your account': 'Link Google or Microsoft to your account',
  'Manage mobile devices with Face ID or biometric login':
    'Manage mobile devices with Face ID or biometric login',
  'Manage passkeys (WebAuthn / Face ID / Touch ID)':
    'Manage passkeys (WebAuthn / Face ID / Touch ID)',
  'Open a deleted company again': 'Open a deleted company again',
  'Remove Google or Microsoft sign-in': 'Remove Google or Microsoft sign-in',
  'See where you are signed in, and sign out other devices':
    'See where you are signed in, and sign out other devices',
  'Switch your account to BankID': 'Switch your account to BankID',
  'Turn on or manage two-factor authentication (2FA)':
    'Turn on or manage two-factor authentication (2FA)',
  'Use and regenerate two-factor authentication (2FA) recovery codes':
    'Use and regenerate two-factor authentication (2FA) recovery codes',
  'Follow up on what you reported': 'Follow up on what you reported',
  'Report a bug or ask for something': 'Report a bug or ask for something',
  'Move from DNB Regnskap or SpareBank 1 Regnskap (Unimicro) to Myntos':
    'Move from DNB Regnskap or SpareBank 1 Regnskap (Unimicro) to Myntos',
  'Get a camt.053, CSV or PDF file from the bank':
    'Get a camt.053, CSV or PDF file from the bank',
  'Connect a webshop, payment provider, POS system, or bank':
    'Connect a webshop, payment provider, POS system, or bank',
};

const PATTERNS: readonly PatternRule[] = [
  ...GLOSSARY_SHARED_PATTERNS,
  {
    pattern: /^Kopier kontonummer (\d+)$/,
    replace: 'Copy account number $1',
  },
  {
    pattern: /^Vis alle (\d+) situasjoner$/,
    replace: 'Show all $1 scenarios',
  },
  {
    pattern: /^Vis alle (\d+) artikler$/,
    replace: 'Show all $1 articles',
  },
  {
    pattern: /^Vis alle (\d+) temaer \((\d+) artikler\)$/,
    replace: 'Show all $1 topics ($2 articles)',
  },
  {
    pattern: /^Hurtigtreff for «(.+)»$/,
    replace: 'Instant matches for "$1"',
  },
  {
    pattern: /^Ingen direkte oppslag for «(.+)»\. Trykk «Spør» for å spørre Myntos KI\.$/,
    replace: 'No direct lookup matches for "$1". Click "Ask" to ask Myntos AI.',
  },
  {
    pattern: /^Ingen direkte oppslag for «(.+)»\. Prøv et kortere søkeord\.$/,
    replace: 'No direct lookup matches for "$1". Try a shorter search term.',
  },
  {
    pattern:
      /^KI er slått av for (.+)\. Søkefeltet søker fortsatt i Kontohjelp og alle hjelpeartikler\.$/,
    replace:
      'AI is turned off for $1. The search box still searches Account Help and all help articles.',
  },
  {
    pattern: /^(.+?) \((\d+)\)$/,
    replace: (match, label, count) => {
      const translated = Object.hasOwn(HELP_TOPIC_LABELS, label)
        ? HELP_TOPIC_LABELS[label]
        : Object.hasOwn(EN_COMMON.exact, label)
          ? EN_COMMON.exact[label]
          : undefined;
      return translated ? `${translated} (${count})` : match;
    },
  },
  {
    pattern: /^(\d{4}) (.+)$/,
    replace: (match, accountNumber, description) => {
      const translated = Object.hasOwn(ACCOUNT_DESCRIPTIONS, description)
        ? ACCOUNT_DESCRIPTIONS[description]
        : Object.hasOwn(ACCOUNT_DESCRIPTIONS_EN, description)
          ? ACCOUNT_DESCRIPTIONS_EN[description]
          : Object.hasOwn(EN_COMMON.exact, description)
            ? EN_COMMON.exact[description]
            : undefined;
      return translated ? `${accountNumber} ${translated}` : match;
    },
  },
];

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
