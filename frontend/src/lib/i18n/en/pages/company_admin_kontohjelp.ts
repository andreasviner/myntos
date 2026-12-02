/**
 * English translation bundle for `/kontohjelp/` (Account Help, NS 4102 chart
 * lookup, accounting glossary, and help article directory).
 *
 * Covers every static string on `/kontohjelp/`, all dynamic UI copy and regex
 * patterns in `kontohjelp.astro` and `kontohjelp.ts`, all 63 backend Kontohjelp
 * booking scenarios, all 40 Regnskapsordbok glossary entries, and all 180
 * standard/agricultural NS 4102 account descriptions.
 */

import type { PatternRule, TranslationBundle } from '../../types';

const HELP_TOPIC_LABELS: Record<string, string> = {
  'Alle temaer': 'All topics',
  'Kom i gang': 'Get started',
  'Oversikt og frister': 'Overview and deadlines',
  'Betaling og bilag': 'Payments and vouchers',
  'Reise og kjørebok': 'Travel and mileage log',
  Bilag: 'Vouchers',
  'Regnskap og budsjett': 'Financial reports and budget',
  'Analyse og KI-revisor': 'Analysis and AI auditor',
  'Faktura, tilbud og timer': 'Invoices, quotes, and time',
  'Kunder og leverandører': 'Customers and suppliers',
  Bankavstemming: 'Bank reconciliation',
  'Merverdiavgift (MVA)': 'Value-added tax (VAT)',
  'Årsavslutning og periodisering': 'Year-end closing and accruals',
  Skattemelding: 'Tax return',
  'Aksjonærregister (RF-1086)': 'Shareholder register (RF-1086)',
  'Årsregnskap (RR-0002)': 'Annual accounts (RR-0002)',
  'Lønn og a-melding': 'Payroll and A-melding',
  Kontoplan: 'Chart of accounts',
  'Avdelinger og prosjekter': 'Departments and projects',
  Landbruk: 'Agriculture',
  'SAF-T og eksport': 'SAF-T and export',
  'Selskap og tilgang': 'Company and access',
  'KI og integrasjoner': 'AI and integrations',
  'Din konto': 'Your account',
  Tilbakemelding: 'Feedback',
};

const ACCOUNT_DESCRIPTIONS: Record<string, string> = {
  'Inventar og utstyr': 'Furniture, fixtures and equipment',
  Kundefordringer: 'Accounts receivable',
  Kontanter: 'Cash on hand',
  Bankinnskudd: 'Bank deposits',
  Aksjekapital: 'Share capital',
  'Annen egenkapital': 'Other equity',
  Privatkonto: "Owner's equity / private account (ENK)",
  'Udekket tap': 'Uncovered loss',
  'Gjeld til kredittinstitusjoner': 'Debt to financial institutions',
  Leverandørgjeld: 'Accounts payable',
  'Betalbar skatt, ikke fastsatt': 'Tax payable, not yet assessed',
  Forskuddstrekk: 'Withholding tax (forskuddstrekk)',
  'Utgående merverdiavgift': 'Output VAT',
  'Inngående merverdiavgift': 'Input VAT',
  'Oppgjørskonto merverdiavgift': 'VAT settlement account',
  'Salgsinntekt, avgiftspliktig høy sats': 'Sales revenue, taxable standard rate (25%)',
  'Salgsinntekt, avgiftspliktig middels sats': 'Sales revenue, taxable reduced rate (15%)',
  'Salgsinntekt, avgiftspliktig lav sats': 'Sales revenue, taxable low rate (12%)',
  'Salgsinntekt, utenfor merverdiavgiftsloven': 'Sales revenue, outside the VAT Act',
  'Salgsinntekt, utførsel (avgiftsfri)': 'Sales revenue, exports (zero-rated)',
  'Annen driftsinntekt': 'Other operating income',
  Renteinntekt: 'Interest income',
  Valutagevinst: 'Foreign exchange gain',
  Varekjøp: 'Purchases of goods (COGS)',
  'Lønn til ansatte': 'Employee salaries',
  Arbeidsgiveravgift: "Employer's national insurance contribution (AGA)",
  'Leie av lokaler': 'Rent of premises',
  'Lys, varme og strøm': 'Electricity, heating, and utilities',
  'Verktøy og inventar': 'Tools, fixtures, and equipment',
  'Fremmed tjeneste (regnskap, revisjon, juridisk)': 'External services (accounting, audit, legal)',
  Kontorrekvisita: 'Office supplies',
  'Datakostnad og programvare': 'IT and software expenses',
  'Telefon og internett': 'Phone and internet',
  'Drivstoff og bilkostnad': 'Fuel and vehicle expenses',
  Reisekostnad: 'Travel expenses',
  'Reklame og markedsføring': 'Advertising and marketing',
  Forsikringspremie: 'Insurance premiums',
  Øreavrunding: 'Rounding differences',
  'Bank- og kortgebyr': 'Bank and card fees',
  'Annen driftskostnad': 'Other operating expenses',
  'Tap på fordringer': 'Bad debt write-offs',
  Rentekostnad: 'Interest expense',
  Valutatap: 'Foreign exchange loss',
  'Betalbar skatt': 'Payable income tax',
  'Årsresultat overført egenkapital': 'Net profit/loss transferred to equity',
  'Overføringer annen egenkapital': 'Transfers to/from other equity',
  'Melkekvote, kjøpt': 'Milk quota, purchased',
  'Driftsbygninger (saldogruppe h)': 'Farm and commercial buildings (depreciation group h)',
  Jordbrukseiendom: 'Agricultural real estate',
  'Traktorer, maskiner og redskap (saldogruppe d)': 'Tractors, machinery, and implements (depreciation group d)',
  'Vare- og lastebiler (saldogruppe c)': 'Vans and lorries (depreciation group c)',
  'Andeler i samvirke (Tine, Nortura, Felleskjøpet)': 'Cooperative shares (Tine, Nortura, Felleskjøpet)',
  'Lager av innkjøpt fôr, gjødsel og såvarer': 'Inventory of purchased feed, fertiliser, and seed',
  'Buskap (husdyr)': 'Livestock',
  'Egenproduserte varer til eget bruk (fôr, såkorn)': 'Self-produced goods for own use (feed, seed grain)',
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
  Kulturlandskapstilskudd: 'Cultural landscape subsidy',
  'Produksjonstilskudd, grovfôrareal': 'Production subsidy, forage acreage',
  Avløsertilskudd: 'Relief worker subsidy (avløsertilskudd)',
  'Tilskudd til avløsning ved sykdom': 'Sick-leave farm relief subsidy',
  'Produksjonstilskudd, husdyr': 'Production subsidy, livestock',
  'Driftstilskudd melk': 'Dairy operating subsidy',
  'Tilskudd til dyr på beite': 'Grazing livestock subsidy',
  'Miljøtilskudd (RMP, økologisk)': 'Environmental subsidy (RMP, organic)',
  'Andre tilskudd': 'Other subsidies',
  'Bunnfradrag og avkorting i tilskudd': 'Base deduction and reductions in subsidies',
  'Jordleie, beiteleie og forpaktning (uten mva)': 'Land lease, grazing lease, and tenancy (no VAT)',
  'Utleie av jakt og fiske (25 %)': 'Hunting and fishing rights rental (25% VAT)',
  'Utleie av melkekvote (25 %)': 'Milk quota leasing income (25% VAT)',
  'Erstatning for avlingsskade og tap av dyr': 'Compensation for crop damage and livestock loss',
  'Skogfond frigitt (utbetalt fra skogfondskonto)': 'Forestry fund released (paid out from Skogfond account)',
  'Såvarer og settepoteter': 'Seeds and seed potatoes',
  Kraftfôr: 'Concentrated animal feed',
  'Grovfôr og halm': 'Roughage and straw',
  'Annet fôr (mineraler, tilskuddsfôr)': 'Other feed (minerals, feed supplements)',
  'Beholdningsendring innkjøpt fôr, gjødsel og såvarer':
    'Inventory change — purchased feed, fertiliser, and seed',
  'Beholdningsendring egenproduserte varer (fôr, korn, poteter)':
    'Inventory change — self-produced goods (feed, grain, potatoes)',
  Plantevernmidler: 'Plant protection products',
  'Medisin til dyr': 'Veterinary medicines',
  'Forbruksmateriell (plast, strø, garn)': 'Consumables (bale wrap, bedding, twine)',
  Handelsgjødsel: 'Commercial fertiliser',
  Kalk: 'Agricultural lime',
  Konserveringsmidler: 'Silage preservatives',
  Veterinær: 'Veterinary services',
  'Inseminering og sædavgift': 'Artificial insemination and breeding fees',
  Husdyrkontroll: 'Livestock recording and milk testing (Husdyrkontroll)',
  'Kjøpt leiekjøring (pressing, tresking, jordarbeid)':
    'Hired contract work (baling, harvesting, tillage)',
  Avløserlag: 'Farm relief cooperative (avløserlag)',
  Landbruksvikar: 'Agricultural relief worker (landbruksvikar)',
  'Kjøp av dyr til buskapen': 'Purchase of livestock',
  'Beholdningsendring buskap': 'Change in livestock inventory',
  'Leie av jord og beite (uten mva)': 'Lease of farmland and pasture (no VAT)',
  Forpaktningsavgift: 'Farm tenancy fee',
  'Leie av melkekvote': 'Lease of milk quota',
  'Avsetning til skogfond (trukket i tømmeroppgjør)':
    'Allocation to forestry fund / Skogfond (deducted in timber settlement)',
  'Gevinst ved avgang av driftsmidler': 'Gain on disposal of fixed assets',
  'Inntekt fra negativ saldo': 'Income from negative depreciation balance',
  'Avskrivning på bygninger og anlegg': 'Depreciation of buildings and plant',
  'Avskrivning på transportmidler': 'Depreciation of vehicles',
  'Avskrivning på maskiner, inventar og utstyr': 'Depreciation of machinery, fixtures, and equipment',
  'Avskrivning på immaterielle eiendeler': 'Amortisation of intangible assets',
  'Nedskrivning av varige driftsmidler og immaterielle eiendeler':
    'Impairment of fixed and intangible assets',
  'Tap ved avgang av driftsmidler': 'Loss on disposal of fixed assets',
  'Forskuddsbetalte kostnader': 'Prepaid expenses',
  'Forskudd fra kunder': 'Customer prepayments',
  'Uopptjent inntekt': 'Deferred (unearned) revenue',
  'Bilgodtgjørelse, opplysningspliktig': 'Mileage allowance, reportable on A-melding',
  'Reisekostnad, opplysningspliktig': 'Travel expenses, reportable on A-melding',
  'Diettkostnad, opplysningspliktig': 'Per diem allowance, reportable on A-melding',
  'Diettkostnad, ikke opplysningspliktig': 'Meals on business travel, non-reportable',
  'Bruk av privat bil i næring (ENK)': 'Business use of private car (ENK)',
  'Gjeld til ansatte (utlegg og reiseregninger)':
    'Amounts owed to employees (expense outlays and travel claims)',
  Feriepenger: 'Holiday pay (feriepenger)',
  'Arbeidsgiveravgift av feriepenger': "Employer's NIC (AGA) on holiday pay",
  'Obligatorisk tjenestepensjon (OTP)': 'Mandatory occupational pension (OTP)',
  'Skyldig arbeidsgiveravgift': "Employer's NIC (AGA) payable",
  'Påløpt arbeidsgiveravgift på feriepenger': "Accrued employer's NIC (AGA) on holiday pay",
  'Skyldig lønn': 'Salaries payable',
  'Skyldige feriepenger': 'Holiday pay payable',
  'Skyldig OTP / pensjon': 'OTP / pension payable',
  'Krav på refusjon fra NAV': 'NAV reimbursement receivable',
  'Refusjon av sykepenger': 'Sick-pay reimbursement (NAV)',
  'Refusjon av foreldrepenger og andre NAV-ytelser':
    'Parental-leave and other NAV benefit reimbursements',
  'Forskuddsbetaling til leverandører': 'Prepayments to suppliers',
  'Andre kortsiktige fordringer / forskudd leverandører':
    'Other short-term receivables / supplier prepayments',
  Pantelån: 'Mortgage / secured loan',
  'Gjeld til eiere og styremedlemmer': 'Debt to shareholders and board members',
  'Annen langsiktig gjeld': 'Other long-term debt',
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
  'Aviser, tidsskrifter og faglitteratur':
    'Newspapers, journals, and professional literature',
  'Møte, kurs og oppdatering': 'Meetings, courses, and professional development',
  Porto: 'Postage',
  'Vedlikehold av bil': 'Vehicle maintenance',
  'Forsikring og trafikkforsikringsavgift bil':
    'Vehicle insurance and road traffic insurance tax',
  'Representasjon, fradragsberettiget': 'Client entertainment (representasjon), tax-deductible',
  'Representasjon, ikke fradragsberettiget':
    'Client entertainment (representasjon), non-deductible',
  'Kontingenter, fradragsberettiget': 'Membership dues, tax-deductible',
  'Kontingenter, ikke fradragsberettiget': 'Membership dues, non-deductible',
  'Gaver, fradragsberettiget': 'Gifts, tax-deductible',
  'Gaver, ikke fradragsberettiget': 'Gifts, non-deductible',
  'Annen kostnad, ikke fradragsberettiget': 'Other expenses, non-deductible',
  'Fordringer på kortselskap og betalingsformidlere':
    'Receivables from card acquirers and payment providers',
  Forskuddsskatt: 'Advance tax (forskuddsskatt)',
  'Utsatt skattefordel': 'Deferred tax asset',
  'Utsatt skatt': 'Deferred tax liability',
  'Endring i utsatt skatt': 'Change in deferred tax',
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
  'Spør om konto, mva, frister — eller søk på f.eks. 7770, EHF …':
    'Ask about accounts, VAT, deadlines — or search e.g. 7770, EHF …',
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
  'Hvilken konto?': 'Which account?',
  'Kontoplan (NS 4102)': 'Chart of accounts (NS 4102)',
  Regnskapsordbok: 'Accounting glossary',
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
  Deaktivert: 'Disabled',
  'Egen konto': 'Custom account',
  Standardkonto: 'Standard account',
  'Relevante hjelpeartikler': 'Relevant help articles',
  'Svarer …': 'Answering …',
  'Fikk ikke kontakt med Myntos KI akkurat nå.': 'Could not reach Myntos AI right now.',
  'Tenker og sjekker regnskapet …': 'Thinking and checking the books …',
  'Myntos KI svarte ikke akkurat nå. Prøv igjen.':
    'Myntos AI did not respond right now. Please try again.',
  'Laster hjelpeartikkel …': 'Loading help article …',
  Hjelpeartikkel: 'Help article',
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
  'Før under Betaling': 'Record under Payments',
  'Før under Betaling →': 'Record under Payments →',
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
  'Gå til Mottatt': 'Go to Inbox',
  'Gå til Mottatt →': 'Go to Inbox →',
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
  'Se Likviditetsprognose': 'View Cash flow forecast',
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
  'Debet og kredit': 'Debit and credit',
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
  'Alle temaer (350)': 'All topics (350)',
  'Kom i gang (14)': 'Get started (14)',
  'Oversikt og frister (12)': 'Overview and deadlines (12)',
  'Betaling og bilag (26)': 'Payments and vouchers (26)',
  'Reise og kjørebok (7)': 'Travel and mileage log (7)',
  'Bilag (6)': 'Vouchers (6)',
  'Regnskap og budsjett (14)': 'Financial reports and budget (14)',
  'Analyse og KI-revisor (5)': 'Analysis and AI auditor (5)',
  'Faktura, tilbud og timer (45)': 'Invoices, quotes, and time (45)',
  'Kunder og leverandører (8)': 'Customers and suppliers (8)',
  'Bankavstemming (15)': 'Bank reconciliation (15)',
  'Merverdiavgift (MVA) (25)': 'Value-added tax (VAT) (25)',
  'Årsavslutning og periodisering (39)': 'Year-end closing and accruals (39)',
  'Skattemelding (8)': 'Tax return (8)',
  'Aksjonærregister (RF-1086) (7)': 'Shareholder register (RF-1086) (7)',
  'Årsregnskap (RR-0002) (6)': 'Annual accounts (RR-0002) (6)',
  'Lønn og a-melding (18)': 'Payroll and A-melding (18)',
  'Kontoplan (8)': 'Chart of accounts (8)',
  'Avdelinger og prosjekter (3)': 'Departments and projects (3)',
  'Landbruk (9)': 'Agriculture (9)',
  'SAF-T og eksport (8)': 'SAF-T and export (8)',
  'Selskap og tilgang (28)': 'Company and access (28)',
  'KI og integrasjoner (24)': 'AI and integrations (24)',
  'Din konto (13)': 'Your account (13)',
  'Tilbakemelding (2)': 'Feedback (2)',
  'Søk i hjelpeartikler': 'Search help articles',
  'Filtrer artikler …': 'Filter articles …',
  'Vis alle 14 artikler': 'Show all 14 articles',
  'Vis alle 12 artikler': 'Show all 12 articles',
  'Vis alle 26 artikler': 'Show all 26 articles',
  'Vis alle 7 artikler': 'Show all 7 articles',
  'Vis alle 6 artikler': 'Show all 6 articles',
  'Vis alle 45 artikler': 'Show all 45 articles',
  'Vis alle 8 artikler': 'Show all 8 articles',
  'Vis alle 15 artikler': 'Show all 15 articles',
  'Vis alle 25 artikler': 'Show all 25 articles',
  'Vis alle 39 artikler': 'Show all 39 articles',
  'Vis alle 18 artikler': 'Show all 18 articles',
  'Vis alle 9 artikler': 'Show all 9 articles',
  'Vis alle 28 artikler': 'Show all 28 articles',
  'Vis alle 24 artikler': 'Show all 24 articles',
  'Vis alle 13 artikler': 'Show all 13 articles',
  'Vis alle 24 temaer (350 artikler)': 'Show all 24 topics (350 articles)',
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
  'Salg 25 % (3000), 15 % (3010), 12 % (3020), utenfor mva (3100), eksport (3120)':
    'Sales 25% VAT (3000), 15% (3010), 12% (3020), outside VAT scope (3100), exports (3120)',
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
  'I ENK kan du kreve fradrag for eget rom i boligen som utelukkende brukes til næringsvirksomhet. Du velger hvert år mellom standardfradraget på 2 250 kr eller faktiske, dokumenterte utgifter (strøm, forsikring, kommunale avgifter) fordelt etter areal. Føres vanligvis ved årsslutt mot privatkonto 2060 via manuelt bilag.':
    'In an ENK you may deduct a dedicated room in your home used exclusively for business. Each year you choose between the standard deduction of NOK 2,250 or actual documented costs (electricity, insurance, municipal fees) allocated by floor area. Usually posted at year-end against 2060 via a manual journal entry.',
  'Ingen merverdiavgift (kode 0). Privat bolig er utenfor mva-området.':
    'No VAT (code 0). A private residence is outside the scope of VAT.',
  'Skatteloven § 6-1, FSFIN § 6-1-3': 'Tax Act (Skatteloven) § 6-1, FSFIN § 6-1-3',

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

  'Domene, webhotell og e-posttjenester': 'Domain names, web hosting, and email services',
  'Domeneavgifter, webhotell, DNS og e-posttjenester er løpende IT-kostnader på konto 6810. Sjekk om leverandøren er norsk (med norsk mva på fakturaen) eller utenlandsk (omvendt avgiftsplikt kode 86).':
    'Domain fees, web hosting, DNS, and email services are recurring IT expenses on account 6810. Check whether the supplier is Norwegian (Norwegian VAT on the invoice) or foreign (reverse-charge VAT code 86).',
  '25 % inngående mva (kode 1) fra norsk leverandør. Kode 86 ved kjøp fra utlandet.':
    '25% input VAT (code 1) from a Norwegian supplier. Code 86 when bought from abroad.',
  'Skatteloven § 6-1, mval. § 3-30 og § 8-1':
    'Tax Act (Skatteloven) § 6-1, VAT Act (mval.) §§ 3-30 and 8-1',

  'PC, mobil og utstyr under 30 000 kr': 'PC, mobile phone, and equipment under NOK 30,000',
  'Utstyr og datautstyr som koster under 30 000 kr (ekskl. mva hvis du har mva-fradrag, inkl. mva hvis du ikke har fradrag), eller har kortere levetid enn 3 år, kan kostnadsføres direkte i kjøpsåret. Bruk 6551 Datautstyr eller 6500 Verktøy og inventar.':
    'Equipment and IT hardware costing under NOK 30,000 (excl. VAT if you can deduct VAT, incl. VAT otherwise), or with a useful life shorter than 3 years, can be expensed directly in the year of purchase. Use 6551 IT equipment or 6500 Tools, fixtures, and equipment.',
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
  'Utgifter til mat og drikke for kunder, leverandører og forretningsforbindelser (representasjon) er som hovedregel IKKE skattemessig fradragsberettiget og gir ALDRI fradrag for mva. Før på 7360 Representasjon, ikke fradragsberettiget. Kun beskjeden bevertning innenfor beløpsgrensen (uten brennevin, i forretningstiden eller i direkte tilknytning til forhandlinger) kan føres på 7350 med skattefradrag. Noter alltid navn på deltakere, bedrift og formål på bilaget.':
    'Food and drink for clients, suppliers, and business contacts (representasjon) is generally NOT tax-deductible and NEVER qualifies for VAT deduction. Post to 7360 Client entertainment, non-deductible. Only modest hospitality within the statutory limit (no spirits, during business hours or directly tied to negotiations) may be posted to 7350 as tax-deductible. Always note attendee names, company, and purpose on the voucher.',
  'Ingen mva-fradrag (kode 0). Servering og representasjon er avskåret fra fradrag.':
    'No VAT deduction (code 0). Catering and client entertainment are excluded from VAT deduction.',
  'Skatteloven § 6-21, FSFIN § 6-21-2, bokføringsforskriften § 5-11, mval. § 8-3':
    'Tax Act (Skatteloven) § 6-21, FSFIN § 6-21-2, Bookkeeping Regulations § 5-11, VAT Act (mval.) § 8-3',

  'Overtidsmat til ansatte': 'Overtime meals for employees',
  'Arbeidsgiver kan dekke overtidsmat skattefritt opptil 200 kr per dag når den ansatte har sammenhengende fravær fra hjemmet på minst 10 timer (arbeidstid + reisevei). Føres på 5910 Kantinekostnad og overtidsmat (eller 7790). Det er ikke mva-fradrag på mat og servering til ansatte.':
    'Employers may cover overtime meals tax-free up to NOK 200 per day when the employee is continuously away from home for at least 10 hours (work + commute). Post to 5910 Canteen costs and overtime meals (or 7790). There is no VAT deduction on meals and catering for employees.',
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
  'Bedriften kan gi skattefrie gaver til ansatte opptil 5 000 kr per år i alminnelige gaver (må være naturalytelse eller gavekort som ikke kan veksles inn i kontanter). I tillegg finnes egne satser for jubileums- og anledningsgaver (for eksempel bryllup, rundt tall fra 50 år, 20 års tjenestetid). Før på 5900 Gaver til ansatte. Ingen mva-fradrag på gaver.':
    'The company may give tax-free general gifts to employees up to NOK 5,000 per year (must be non-cash items or non-redeemable gift cards). Separate allowances also apply for milestone and occasion gifts (e.g. wedding, 50th+ milestone birthdays, 20 years of service). Post to 5900 Gifts to employees. No VAT deduction on gifts.',
  'Ingen mva-fradrag (kode 0). Gaver er avskåret fra mva-fradrag.':
    'No VAT deduction (code 0). Gifts are excluded from VAT deduction.',
  'FSFIN § 5-15-1, mval. § 8-3 første ledd bokstav f':
    'Tax Regulations (FSFIN) § 5-15-1, VAT Act (mval.) § 8-3(1)(f)',

  'Gaver og reklameartikler til kunder og samarbeidspartnere':
    'Gifts and promotional items for clients and partners',
  'Gaver til kunder er som hovedregel ikke fradragsberettiget (konto 7430, ingen mva-fradrag). Unntaket er enkle reklamegjenstander med firmalogo og bagatellmessig verdi (inntil 316 kr inkl. mva for skatt, og maks 100 kr inkl. mva for mva-fradrag på profilartikler). Slike reklameartikler føres på 7420 eller 7320.':
    'Gifts to clients are generally non-deductible (account 7430, no VAT deduction). The exception is simple promotional items bearing the company logo of trivial value (up to NOK 316 incl. VAT for tax, and max NOK 100 incl. VAT for VAT deduction on branded items). Post such promotional items to 7420 or 7320.',
  'Ingen mva-fradrag (kode 0) på gaver over 100 kr inkl. mva. Reklameartikler med verdi inntil 100 kr kan gi 25 % mva-fradrag (kode 1).':
    'No VAT deduction (code 0) on gifts over NOK 100 incl. VAT. Promotional items up to NOK 100 may qualify for 25% input VAT (code 1).',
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
  'Når en mva-registrert bedrift importerer varer fra utlandet, fakturerer leverandøren uten norsk mva. Selve varekjøpet føres på 4000 med kode 81 (25 % innførselsmva med fradragsrett) eller kode 83 (15 % matvarer) basert på tolldeklarasjonen. Har du betalt mva ved grensen på faktura fra speditør eller Tolletaten (ikke-registrert eller eldre ordning), brukes typen «Mva betalt ved innførsel» mot konto 2710 med kode 14 (eller 15).':
    'When a VAT-registered company imports goods from abroad, the supplier invoices without Norwegian VAT. Post the goods purchase to 4000 with code 81 (25% deductible import VAT) or code 83 (15% foodstuffs) based on the customs declaration. If you paid VAT at the border via a freight forwarder or Norwegian Customs (unregistered or legacy scheme), use "VAT paid on import" against account 2710 with code 14 (or 15).',
  'Innførsel med omvendt avgiftsplikt: kode 81 (25 %, fradragsrett) eller kode 83 (15 %, mat). Ren mva-faktura fra speditør/tollpass: kode 14 (25 %) eller 15 (15 %).':
    'Reverse-charge import: code 81 (25%, deductible) or code 83 (15%, food). Pure VAT invoice from freight forwarder/customs: code 14 (25%) or 15 (15%).',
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
  'Lønn til ansatte (inkludert deg selv hvis du er ansatt i eget AS) skal kjøres gjennom /lonn/ og innrapporteres i a-meldingen på /amelding/. Myntos posterer bruttolønn på 5000, feriepenger på 5020, arbeidsgiveravgift på 5400/5401 og OTP på 5940 automatisk. Fra 1. januar 2026 er skattetrekkskonto (1950) avviklet: forskuddstrekk på 2600 betales direkte til Skatteetaten senest første virkedag etter lønnsutbetaling.':
    "Salaries to employees (including yourself if employed by your own AS) must be run through /lonn/ and reported in the A-melding on /amelding/. Myntos automatically posts gross salary to 5000, holiday pay to 5020, employer's NIC (AGA) to 5400/5401, and OTP to 5940. From 1 January 2026 the tax withholding bank account (1950) is abolished: withholding tax on 2600 is paid directly to Skatteetaten no later than the first business day after payday.",
  'Ingen merverdiavgift (kode 0). Lønn og personalkostnader er utenfor mva-loven.':
    'No VAT (code 0). Payroll and personnel costs are outside the VAT Act.',
  'Skattebetalingsloven § 5-12 (2026-reformen), a-opplysningsloven, OTP-loven':
    'Tax Payment Act § 5-12 (2026 reform), A-melding Act, Mandatory Occupational Pension (OTP) Act',

  'Utbytte til aksjonærer i AS': 'Dividends to shareholders in an AS',
  'Utbytte i et AS er disponering av overskudd, ikke en kostnad i selskapet. Ved årsavslutning avsettes utbytte ved å debitere 8920 Avsatt utbytte og kreditere 2800 Avsatt utbytte (gjeld til aksjonærer). Når pengene utbetales etter vedtak på generalforsamling, debiteres 2800 og krediteres 1920 Bankinnskudd. Utbytte må registreres på /aksjonaer/ for riktig Aksjonærregisteroppgave (RF-1086).':
    'Dividends in an AS are an allocation of profit, not a deductible expense. At year-end, accrue dividends by debiting 8920 Proposed dividends and crediting 2800 Dividends payable (liability to shareholders). Once paid after general meeting approval, debit 2800 and credit 1920 Bank deposits. Register dividends on /aksjonaer/ for an accurate Shareholder Register Statement (RF-1086).',
  'Aksjeloven § 8-1 og § 8-2, skatteforvaltningsloven § 7-7 (RF-1086)':
    'Limited Liability Companies Act (Aksjeloven) §§ 8-1 and 8-2, Tax Administration Act § 7-7 (RF-1086)',

  'Privatuttak og innskudd av egne penger (ENK)':
    'Private withdrawals and owner deposits (ENK)',
  'I et enkeltpersonforetak (ENK) kan du ikke ansette deg selv eller ta ut lønn. Penger du overfører fra firmakonto til privat bruk føres som «Uttak til eier» på 2060 Privatkonto (ikke en kostnad). Setter du inn egne penger i foretaket, føres det som «Innskudd fra eier» på 2050 (ikke inntekt). Du skatter av overskuddet i foretaket uansett hvor mye du tar ut.':
    "In a sole proprietorship (ENK) you cannot employ yourself or draw a salary. Transfers from the business account for private use are recorded as an owner withdrawal on 2060 Owner's private account (not an expense). Injecting your own funds is recorded as an owner deposit on 2050 (not income). You are taxed on the business profit regardless of how much you withdraw.",
  'Skatteloven § 12-10, regnskapsloven / NS 4102 klasse 2':
    'Tax Act (Skatteloven) § 12-10, Accounting Act / NS 4102 class 2',

  'Forskuddsskatt og selskapsskatt i AS': 'Advance tax and corporate income tax in an AS',
  'Et AS betaler forskuddsskatt i to terminer (15. februar og 15. april året etter inntektsåret). Selve skattekostnaden (22 %) bokføres ved årsavslutning på 8300 mot 2500 Betalbar skatt. Når du betaler forskuddsskatt eller restskatt til Skatteetaten, føres utbetalingen mot 2540 (eller direkte mot 2500) slik at skattegjelden gjøres opp. Skatt er aldri en fradragsberettiget driftskostnad.':
    'An AS pays advance corporate tax in two instalments (15 February and 15 April of the following year). The 22% tax expense is booked at year-end on 8300 against 2500 Tax payable. When paying advance or residual tax to Skatteetaten, post the payment against 2540 (or directly against 2500) to settle the liability. Income tax is never a deductible operating expense.',
  'Skattebetalingsloven § 10-20, skatteloven § 6-15':
    'Tax Payment Act § 10-20, Tax Act (Skatteloven) § 6-15',

  'Forskuddsskatt for eier i ENK': 'Advance tax (forskuddsskatt) for an ENK owner',
  'I et enkeltpersonforetak (ENK) er det du personlig som er skattesubjekt, ikke foretaket. Betaler du forskuddsskatt fra firmakontoen, skal den føres som «Uttak til eier» på 2060 Privatkonto. Den er ikke en driftskostnad og gir ikke fradrag i næringsregnskapet.':
    "In an ENK, you personally — not the business — are the taxpayer. If you pay advance tax from the business bank account, record it as an owner withdrawal on 2060 Owner's private account. It is not a business expense and gives no deduction in the business accounts.",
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

  'Bøter, parkeringsgebyr og forsinkelsesgebyr til det offentlige':
    'Fines, parking tickets, and public late-filing penalties',
  'Bøter, fartsbøter, parkeringsgebyrer, tvangsmulkt og forsinkelsesgebyr til Skatteetaten eller Brønnøysund gir IKKE skattefradrag. Før på 7798 Annen kostnad, ikke fradragsberettiget (eller egen ikke-fradragsberettiget konto i 779x) slik at den er enkel å skille ut ved skattemeldingen.':
    'Fines, speeding tickets, parking penalties, coercive fines (tvangsmulkt), and late fees paid to Skatteetaten or Brønnøysundregistrene are NOT tax-deductible. Post to 7798 Other expenses, non-deductible (or another dedicated non-deductible 779x account) so they are easily excluded on the tax return.',
  'Skatteloven § 6-1 (ikke-fradragsberettigede sanksjoner)':
    'Tax Act (Skatteloven) § 6-1 (non-deductible penalties)',

  'Salgsinntekt (varer og tjenester, med eller uten mva)':
    'Sales revenue (goods and services, with or without VAT)',
  'Ordinært avgiftspliktig salg i Norge føres på 3000 (25 %, kode 3), 3010 (15 % mat, kode 31) eller 3020 (12 % persontransport/overnatting, kode 33). Er bedriften ikke mva-registrert eller omsetningen er unntatt (for eksempel helse eller undervisning), brukes 3100 (kode 6). Salg til kunder i utlandet (utførsel) føres på 3120 (kode 52). Opprett faktura på /faktura/ for automatisk nummerering, EHF og reskontro.':
    'Standard taxable sales in Norway go to 3000 (25%, code 3), 3010 (15% food, code 31), or 3020 (12% passenger transport/lodging, code 33). If the business is not VAT-registered or the supply is exempt (e.g. healthcare or education), use 3100 (code 6). Exports to foreign customers go to 3120 (code 52). Issue invoices on /faktura/ for automatic numbering, EHF, and sub-ledger tracking.',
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
  'Purregebyr føres på 3900 Annen driftsinntekt og forsinkelsesrente på 8050 Renteinntekt. Begge deler er unntatt mva (erstatning/finans) og skal faktureres uten mva. Send purring og inkassovarsel direkte fra den forfalte fakturaen på /faktura/.':
    'Reminder fees go to 3900 Other operating income and late-payment interest goes to 8050 Interest income. Both are VAT-exempt (compensation/finance) and must be billed without VAT. Send payment reminders and debt collection notices directly from the overdue invoice on /faktura/.',
  'Ingen merverdiavgift (kode 0). Purregebyr og forsinkelsesrente er unntatt mva.':
    'No VAT (code 0). Reminder fees and late-payment interest are exempt from VAT.',
  'Inkassoforskriften § 1-2, forsinkelsesrenteloven, mval. § 3-6':
    'Debt Collection Regulations § 1-2, Late Payment Interest Act, VAT Act (mval.) § 3-6',

  'Mva-oppgjør (betale eller få tilbake mva fra Skatteetaten)':
    'VAT settlement (paying VAT to or receiving a refund from Skatteetaten)',
  'Når en mva-termin er levert på /mva/, samles skyldig eller tilgode mva på 2740 Oppgjørskonto merverdiavgift. Selve bankbetalingen til eller utbetalingen fra Skatteetaten føres mot 2740 med kode 0 («Oppgjør av mva-melding til Skatteetaten» eller «Utbetaling av mva-melding fra Skatteetaten»). Dette er oppgjør av balansepost og er aldri en ny kostnad eller inntekt.':
    'Once a VAT return is submitted on /mva/, VAT payable or refundable is collected in 2740 VAT settlement account. The bank payment to or refund from Skatteetaten is posted against 2740 with code 0. This settles a balance-sheet item and is never a new expense or revenue.',
  'Ingen merverdiavgift (kode 0). Skal ikke inn i neste mva-melding.':
    'No VAT (code 0). Must not be included in the next VAT return.',
  'Bokføringsloven, NS 4102 konto 2740': 'Bookkeeping Act, NS 4102 account 2740',

  'Lån, nedbetaling (avdrag) og rentekostnader': 'Loans, principal repayments, and interest expense',
  'Opptak av lån føres på 2220 Gjeld til kredittinstitusjoner (ikke inntekt). Når du betaler et terminbeløp, må det deles i to linjer: selve avdraget reduserer gjelden på 2220 (ikke kostnad), mens rentene føres på 8150 Rentekostnad (gir skattefradrag). Termingebyr føres på 7770 Bank- og kortgebyr.':
    'Drawing down a loan is posted to 2220 Debt to financial institutions (not income). Each instalment must be split: the principal repayment reduces the liability on 2220 (not an expense), while interest is posted to 8150 Interest expense (tax-deductible). Instalment fees go to 7770 Bank and card fees.',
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

  // --- All 40 backend Regnskapsordbok glossary entries (catalogue.py) ---
  'De to sidene i dobbel bokføring. Hvert bilag må ha lik sum på debet og kredit. Eiendeler og kostnader øker på debet, mens inntekter, gjeld og egenkapital øker på kredit.':
    'The two sides of double-entry bookkeeping. Every voucher must have equal total debits and credits. Assets and expenses increase on debit, while revenue, liabilities, and equity increase on credit.',
  'Når du betaler 1 000 kr i husleie (uten mva) fra bankkontoen, føres 1 000 kr til debet på 6300 Leie av lokaler og 1 000 kr til kredit på 1920 Bankinnskudd.':
    'When you pay NOK 1,000 in rent (no VAT) from the bank account, debit 6300 Rent of premises for NOK 1,000 and credit 1920 Bank deposits for NOK 1,000.',

  'Dobbel bokføring': 'Double-entry bookkeeping',
  'Grunnprinsippet i alt norsk regnskap: hver økonomisk hendelse føres på minst to kontoer med lik sum i debet og kredit, slik at balansen alltid går opp.':
    'The core principle of all Norwegian accounting: every financial event is posted to at least two accounts with equal debits and credits so the balance sheet always balances.',
  'En utsendt faktura øker både salgsinntekten på 3000 (kredit) og det kunden skylder deg på 1500 Kundefordringer (debet).':
    'An issued invoice increases both sales revenue on 3000 (credit) and what the customer owes you on 1500 Accounts receivable (debit).',

  'Dokumentasjonen som beviser en transaksjon i regnskapet, for eksempel en kvittering, faktura, bankutskrift eller lønnsslipp. Etter bokføringsloven må primærdokumentasjon oppbevares i fem år, og bokførte bilag kan ikke slettes, bare reverseres.':
    'The supporting documentation evidencing a bookkeeping transaction, such as a receipt, invoice, bank statement, or payslip. Under the Norwegian Bookkeeping Act, primary documentation must be retained for five years, and posted vouchers cannot be deleted — only reversed.',
  'PDF-fakturaen du laster opp på /kontantstrom/ eller mottar som EHF på /innkommende/ lagres fast sammen med bilagsnummeret.':
    'The PDF invoice you upload on /kontantstrom/ or receive via EHF on /innkommende/ is permanently stored together with the voucher number.',

  'En samlet oversikt over alle bokførte bilagslinjer sortert per regnskapskonto, med inngående balanse, bevegelser og utgående saldo.':
    'A complete ledger of all posted voucher lines grouped by account, showing opening balance, movements, and closing balance.',
  'Vil du se alt som er ført på 6810 Datakostnad i år, åpner du hovedboken på /regnskap/ eller filtrerer på kontoen under /bilag/.':
    'To inspect everything posted to 6810 IT expenses this year, open the general ledger on /regnskap/ or filter by account under /bilag/.',

  'En tabell som viser alle kontoer i regnskapet med inngående saldo, endring i perioden og utgående saldo. Brukes ofte til kontroll og ved bytte av regnskapsprogram.':
    'A table listing every account with opening balance, period movement, and closing balance. Widely used for review and when migrating between accounting systems.',
  'På /regnskap/ kan du eksportere saldobalansen til PDF eller Excel CSV, og på /inngaende-balanse/ kan du importere en saldobalanse fra forrige program.':
    'On /regnskap/ you can export the trial balance to PDF or Excel CSV, and on /inngaende-balanse/ you can import a trial balance from your previous software.',

  'Oversikten over alle inntekter (kontoklasse 3 og 8) minus alle kostnader (kontoklasse 4 til 8) i en periode. Viser om bedriften går med overskudd eller underskudd.':
    'A summary of all revenue (account classes 3 and 8) minus all expenses (classes 4 to 8) over a period, showing whether the business made a profit or loss.',
  'Har du 800 000 kr i inntekter og 550 000 kr i kostnader, viser resultatregnskapet et resultat før skatt på 250 000 kr.':
    'With NOK 800,000 in revenue and NOK 550,000 in expenses, the income statement shows a pre-tax profit of NOK 250,000.',

  'Et øyeblikksbilde på en bestemt dato av hva bedriften eier (eiendeler, klasse 1) og hvordan det er finansiert (egenkapital og gjeld, klasse 2). Summen av eiendeler er alltid lik egenkapital pluss gjeld.':
    'A snapshot on a specific date of what the company owns (assets, class 1) and how it is financed (equity and liabilities, class 2). Total assets always equal equity plus liabilities.',
  'Per 31. desember viser balansen bankinnskudd, utestående kundefordringer, utstyr, leverandørgjeld, skyldig mva og opptjent egenkapital.':
    'As of 31 December, the balance sheet shows bank deposits, open receivables, equipment, accounts payable, VAT owed, and retained earnings.',

  'Verdien som tilhører eierne etter at all gjeld er trukket fra eiendelene. Består typisk av innskutt kapital (aksjekapital 2000) og opptjent egenkapital (2050).':
    'The value belonging to the owners after deducting all liabilities from assets. Typically consists of paid-in capital (share capital 2000) and retained earnings (2050).',
  'Starter du et AS med 30 000 kr i aksjekapital og får 100 000 kr i overskudd etter skatt uten utbytte, øker egenkapitalen til 130 000 kr.':
    'If you start an AS with NOK 30,000 share capital and earn NOK 100,000 net profit after tax with no dividends, equity increases to NOK 130,000.',

  'Eiendeler (aktiva)': 'Assets (eiendeler / aktiva)',
  'Alt av verdi bedriften eier eller har til gode (kontoklasse 1): penger i banken, kundefordringer, varelager, maskiner og bygninger.':
    'Everything of value the company owns or is owed (account class 1): cash in the bank, accounts receivable, inventory, machinery, and buildings.',
  'Konto 1920 Bankinnskudd, 1500 Kundefordringer og 1250 Inventar og utstyr er alle eiendeler.':
    'Accounts 1920 Bank deposits, 1500 Accounts receivable, and 1250 Furniture, fixtures, and equipment are all assets.',

  'Gjeld (passiva)': 'Liabilities (gjeld / passiva)',
  'Alt bedriften skylder andre (kontoklasse 2 fra 2100 til 2999): banklån, ubetalte leverandørfakturaer, skyldig mva, forskuddstrekk og feriepenger.':
    'Everything the company owes others (account class 2 from 2100 to 2999): bank loans, unpaid supplier invoices, VAT payable, withholding tax, and holiday pay.',
  'Konto 2400 Leverandørgjeld og 2740 Oppgjørskonto merverdiavgift viser hva som forfaller til leverandører og Skatteetaten.':
    'Accounts 2400 Accounts payable and 2740 VAT settlement account show what is due to suppliers and Skatteetaten.',

  'Omløpsmidler og anleggsmidler': 'Current assets and fixed assets',
  'Anleggsmidler er varige eiendeler til bruk i driften (maskiner, biler, bygg). Omløpsmidler er eiendeler som omsettes raskt, som bankinnskudd, kundefordringer og varelager.':
    'Fixed assets (anleggsmidler) are long-term assets used in operations (machinery, vehicles, buildings). Current assets (omløpsmidler) turn over quickly, such as bank cash, receivables, and inventory.',
  'En varebil som skal brukes i fem år er et anleggsmiddel på 1230, mens pengene på driftskonto 1920 er et omløpsmiddel.':
    'A van to be used for five years is a fixed asset on 1230, while cash in operating bank account 1920 is a current asset.',

  'En statlig forbruksavgift på de fleste varer og tjenester (25 % alminnelig sats, 15 % næringsmidler, 12 % persontransport og overnatting). Bedrifter må registrere seg i Merverdiavgiftsregisteret når avgiftspliktig omsetning passerer 50 000 kr i løpet av 12 måneder.':
    'A national consumption tax on most goods and services (25% standard rate, 15% foodstuffs, 12% passenger transport and lodging). Businesses must register in the VAT Register once taxable turnover exceeds NOK 50,000 within a 12-month period.',
  'En konsulent fakturerer 10 000 kr + 25 % mva (2 500 kr) = 12 500 kr totalt. De 2 500 kr er statens penger, ikke bedriftens inntekt.':
    'A consultant invoices NOK 10,000 + 25% VAT (NOK 2,500) = NOK 12,500 total. The NOK 2,500 belongs to the state, not the business.',

  'Merverdiavgiften du legger på når du selger varer og tjenester til kundene dine. Bokføres på konto 2700 som gjeld til staten fram til mva-oppgjøret.':
    'The VAT you add when selling goods and services to customers. Posted to account 2700 as a liability to the state until VAT settlement.',
  'Utsteder du en faktura på 12 500 kr inkl. 25 % mva, bokføres 10 000 kr som salgsinntekt (3000) og 2 500 kr som utgående mva (2700).':
    'When you issue an invoice for NOK 12,500 incl. 25% VAT, NOK 10,000 is posted as sales revenue (3000) and NOK 2,500 as output VAT (2700).',

  'Merverdiavgiften du betaler når du kjøper varer og tjenester til avgiftspliktig drift. Bokføres på konto 2710 og trekkes fra utgående mva i mva-meldingen.':
    'The VAT you pay when purchasing goods and services for VAT-liable operations. Posted to account 2710 and deducted from output VAT on the VAT return.',
  'Kjøper du kontorrekvisita for 1 250 kr inkl. mva, er 1 000 kr kostnad (6800) og 250 kr inngående mva (2710) som du får fradrag for.':
    'If you buy office supplies for NOK 1,250 incl. VAT, NOK 1,000 is an expense (6800) and NOK 250 is deductible input VAT (2710).',

  'Ordning der det er kjøperen, ikke selgeren, som beregner og rapporterer mva. Brukes ved kjøp av tjenester fra utlandet (kode 86/87) og ved import av varer (kode 81/83).':
    'A mechanism where the buyer rather than the seller calculates and reports VAT. Used for services bought from abroad (code 86/87) and imported goods (code 81/83).',
  'En faktura fra Google Ads på 4 000 kr uten mva føres med kode 86: Myntos beregner 1 000 kr i både utgående (2700) og inngående (2710) mva slik at det går i null.':
    'A NOK 4,000 Google Ads invoice without VAT is posted with code 86: Myntos computes NOK 1,000 in both output (2700) and input (2710) VAT so the net effect is zero.',

  'Oppgaven du sender til Skatteetaten hver termin (normalt annenhver måned) som viser utgående mva minus inngående mva. Differansen betales inn eller utbetales til gode.':
    'The return submitted to Skatteetaten every VAT period (usually bi-monthly) showing output VAT minus input VAT. The difference is paid or refunded.',
  'På /mva/ ser du tallene for hver termin, kontrollerer meldingen hos Skatteetaten og sender den inn med ID-porten.':
    'On /mva/ you review the figures for each period, validate the return with Skatteetaten, and submit it via ID-porten.',

  'Kontoplan og NS 4102': 'Chart of accounts and NS 4102',
  'Den norske standarden for firesifrede regnskapskontoer. Første siffer angir kontoklasse: 1 eiendeler, 2 egenkapital og gjeld, 3 inntekter, 4 varekostnad, 5 lønn, 6-7 andre driftskostnader og 8 finans/skatt.':
    'The Norwegian standard for four-digit bookkeeping accounts. The first digit denotes the class: 1 assets, 2 equity and liabilities, 3 revenue, 4 COGS, 5 payroll, 6–7 other operating expenses, and 8 finance/tax.',
  'På /kontoplan/ kan du se alle kontoene i bedriften din, legge til nye og velge hvilken post i næringsspesifikasjonen hver konto hører til.':
    'On /kontoplan/ you can view all accounts in your company, add new ones, and choose which business-specification line item each account maps to.',

  'Reskontro (kunde- og leverandørspesifikasjon)':
    'Sub-ledger / Reskontro (customer and supplier ledger)',
  'Underregnskap som viser saldo og åpne poster per enkelt kunde (mot 1500) eller leverandør (mot 2400). Påkrevd etter bokføringsloven når du selger eller kjøper på kreditt.':
    'A sub-ledger showing balances and open items per individual customer (reconciling to 1500) or supplier (reconciling to 2400). Mandatory under the Bookkeeping Act whenever selling or buying on credit.',
  'På /regnskap/ finner du aldersfordelt kunde- og leverandørspesifikasjon som viser hvilke fakturaer som har forfalt med 30, 60 eller 90 dager.':
    'On /regnskap/ you will find aged customer and supplier schedules showing which invoices are 30, 60, or 90 days overdue.',

  'Penger kunder skylder deg for utstedte fakturaer som ennå ikke er betalt. Føres på konto 1500 og går ned når kunden betaler.':
    'Money customers owe you for issued invoices not yet paid. Tracked on account 1500 and cleared when the customer pays.',
  'Når du utsteder en faktura på /faktura/, øker 1500 Kundefordringer til betalingen registreres eller matches i bankavstemmingen.':
    'When you issue an invoice on /faktura/, 1500 Accounts receivable increases until payment is recorded or matched in bank reconciliation.',

  'Penger bedriften skylder leverandører for mottatte fakturaer som ennå ikke er betalt. Føres på konto 2400 fram til forfall og betaling.':
    'Money the company owes suppliers for received invoices not yet paid. Tracked on account 2400 until due date and payment.',
  'En mottatt EHF-faktura på /innkommende/ eller en registrert regning på /leverandorfaktura/ legger seg på 2400 til du betaler den.':
    'An incoming EHF invoice on /innkommende/ or a registered bill on /leverandorfaktura/ sits on 2400 until you pay it.',

  'En negativ faktura som helt eller delvis opphever en allerede utstedt faktura. Etter bokføringsforskriften kan en utstedt faktura aldri endres eller slettes; feil må alltid rettes med kreditnota.':
    'A negative invoice that cancels an issued invoice in whole or in part. Under the Bookkeeping Regulations an issued invoice can never be edited or deleted; errors must always be corrected with a credit note.',
  'Skrev du feil beløp på faktura 1042, lager du en kreditnota fra fakturaen på /faktura/ og utsteder deretter en ny, riktig faktura.':
    'If you entered the wrong amount on invoice 1042, create a credit note from that invoice on /faktura/ and then issue a new, corrected invoice.',

  'EHF og Peppol': 'EHF and Peppol',
  'Elektronisk handelsformat (EHF) er den norske standarden for maskinlesbare fakturaer sendt over Peppol-nettverket, rett fra ett regnskapsprogram til et annet uten PDF og manuell punching.':
    'Elektronisk handelsformat (EHF) is the Norwegian standard for machine-readable e-invoices exchanged over the Peppol network directly between accounting systems without PDFs or manual data entry.',
  'Slår du på e-faktura på /organisasjon/, mottar du leverandørfakturaer rett i /innkommende/ og kan sende EHF med ett klikk fra /faktura/.':
    'Enable e-invoicing on /organisasjon/ to receive supplier invoices directly in /innkommende/ and send EHF with one click from /faktura/.',

  'Å fordele en inntekt eller kostnad over de månedene den faktisk gjelder, i stedet for at hele beløpet belaster måneden fakturaen ble betalt.':
    'Spreading revenue or an expense over the months it actually applies to, rather than hitting the single month the invoice was paid.',
  'Betaler du 24 000 kr i årsforsikring 1. oktober, fordeler /periodisering/ 2 000 kr per måned slik at 6 000 kr tilhører i år og 18 000 kr forskyves til neste år.':
    'If you pay NOK 24,000 for annual insurance on 1 October, /periodisering/ allocates NOK 2,000 per month so NOK 6,000 belongs to this year and NOK 18,000 is deferred to next year.',

  Aktivering: 'Capitalisation (aktivering)',
  'Å føre et større innkjøp som en eiendel i balansen i stedet for å kostnadsføre hele beløpet i kjøpsåret. Påkrevd skattemessig for varige driftsmidler fra 30 000 kr med levetid på minst tre år.':
    'Recording a major purchase as an asset on the balance sheet instead of expensing the entire amount in the purchase year. Required for tax purposes for durable assets from NOK 30,000 with a useful life of at least three years.',
  'En ny maskin til 60 000 kr aktiveres på konto 1250 og registreres i /anlegg/ for årlig avskrivning.':
    'A new machine costing NOK 60,000 is capitalised on account 1250 and registered in /anlegg/ for annual depreciation.',

  'Avskrivning og saldoavskrivning': 'Depreciation and declining-balance tax depreciation (saldo)',
  'Den årlige verdireduksjonen på aktiverte driftsmidler, som føres som kostnad i resultatregnskapet. Skattemessig beregnes avskrivningen som en fast prosent av gjenstående saldo i hver saldogruppe (for eksempel 30 % i gruppe a, 20 % i d).':
    'The annual write-down in value of capitalised fixed assets, booked as an expense on the income statement. For Norwegian tax purposes, depreciation is calculated as a fixed percentage of the remaining pool balance in each depreciation group (e.g. 30% in group a, 20% in group d).',
  'En datamaskin til 40 000 kr i saldogruppe a (30 %) avskrives med 12 000 kr år 1, slik at 28 000 kr står igjen på balansen til år 2.':
    'A NOK 40,000 computer in depreciation group a (30%) is depreciated by NOK 12,000 in year 1, leaving NOK 28,000 on the balance sheet for year 2.',

  'Inngående balanse (IB)': 'Opening balance (IB)',
  'Startverdiene på balansekontoene (klasse 1 og 2) den første dagen i regnskapsåret. Skal alltid være identisk med utgående balanse (UB) fra forrige år.':
    'The starting balances on balance-sheet accounts (classes 1 and 2) on the first day of the financial year. Must always equal the prior year’s closing balance (UB).',
  'Bytter du fra et annet regnskapsprogram, legger du inn IB på /inngaende-balanse/ eller laster opp SAF-T-filene på /tidligere-program/.':
    'When switching from another accounting system, enter your opening balance on /inngaende-balanse/ or upload SAF-T files on /tidligere-program/.',

  'Prosessen der du avslutter et regnskapsår: beregner skatt (AS), disponerer årsresultatet mot egenkapitalen og låser året slik at tallene blir klare for skattemelding og årsregnskap.':
    'The process of closing a financial year: calculating income tax (AS), allocating net profit/loss to equity, and locking the year so figures are ready for the tax return and annual accounts.',
  'På /arsavslutning/ ser du foreløpig resultat, legger inn skatt og avslutter året med ett lukkebilag.':
    'On /arsavslutning/ you review preliminary profit, enter tax, and close the year with one closing voucher.',

  'Skattemelding og næringsspesifikasjon': 'Tax return and business specification',
  'Årlig innrapportering til Skatteetaten innen 31. mai. Næringsspesifikasjonen oversetter kontoplanen din til Skatteetatens standardposter for resultat, balanse og skatteberegning.':
    'Annual filing to Skatteetaten due by 31 May. The business specification (næringsspesifikasjon) maps your chart of accounts to Skatteetaten’s standard income statement, balance sheet, and tax calculation items.',
  'Når året er lukket på /arsavslutning/, bygger /skattemelding/ hele meldingen for både AS og ENK og sender den direkte via Altinn.':
    'Once the year is closed on /arsavslutning/, /skattemelding/ builds the full return for both AS and ENK and submits it directly via Altinn.',

  'Offentlig regnskap som alle aksjeselskaper (AS) må sende inn til Regnskapsregisteret i Brønnøysund innen 31. juli. Inneholder resultatregnskap, balanse og obligatoriske noter.':
    'Public financial statements that every Norwegian AS must submit to Regnskapsregisteret in Brønnøysund by 31 July. Contains the income statement, balance sheet, and mandatory notes.',
  'På /aarsregnskap/ genererer Myntos noter for små foretak, styre- og generalforsamlingsprotokoll og sender RR-0002 via Altinn 3.':
    'On /aarsregnskap/, Myntos generates small-enterprise notes, board and general meeting minutes, and files RR-0002 via Altinn 3.',

  'Aksjonærregisteroppgaven (RF-1086)': 'Shareholder register statement (RF-1086)',
  'Årlig oppgave alle norske AS må levere til Skatteetaten innen 31. januar. Viser hvem som eier aksjene, eventuelle kjøp/salg og utbetalt utbytte i løpet av året.':
    'Annual return all Norwegian AS companies must submit to Skatteetaten by 31 January. Reports who owns the shares, any share transfers, and dividends paid during the year.',
  'Oppdater aksjeeierboken på /aksjonaer/ og send inn RF-1086 direkte fra Myntos via Altinn 3 systembruker.':
    'Update the shareholder register on /aksjonaer/ and submit RF-1086 directly from Myntos via an Altinn 3 system user.',

  'Standard Audit File for Tax: lovpålagt XML-format for eksport av regnskapsdata i Norge. Brukes både ved kontroll fra Skatteetaten og når du flytter regnskapet mellom programmer.':
    'Standard Audit File for Tax: statutory XML format for exporting accounting data in Norway. Used both for Skatteetaten audits and when migrating books between programs.',
  'På /saft/ kan du kontrollere og eksportere gyldig SAF-T v1.30 eller v1.40 når som helst.':
    'On /saft/ you can validate and export compliant SAF-T v1.30 or v1.40 files at any time.',

  'Kontrollen som sikrer at hver eneste transaksjon på bankutskriften stemmer overens med det som er bokført på bankkonto 1920 i regnskapet, krone for krone.':
    'The verification ensuring every single transaction on the bank statement matches what is posted to bank account 1920 in the books, down to the last øre.',
  'Last opp en camt.053-fil fra nettbanken på /bank/ for å koble banklinjer til bilag, fakturaer og regler.':
    'Upload a camt.053 bank statement on /bank/ to match bank lines against vouchers, invoices, and rules.',

  'Månedlig rapport til Skatteetaten, NAV og SSB med opplysninger om lønn, arbeidsforhold, forskuddstrekk og arbeidsgiveravgift. Fristen er den 5. i måneden etter lønnsutbetalingen.':
    "Monthly report to Skatteetaten, NAV, and Statistics Norway (SSB) covering payroll, employment relationships, withholding tax, and employer's NIC. Due on the 5th of the month following payday.",
  'Etter lønnskjøring på /lonn/ sender du a-melding (A02) direkte på /amelding/ og får tilbakebetaling/KID i A03.':
    'After running payroll on /lonn/, submit the A-melding (A02) directly on /amelding/ and receive payment details and KID in A03.',

  'Arbeidsgiveravgift (AGA)': "Employer's national insurance contribution (AGA)",
  'Avgift arbeidsgiver betaler til folketrygden på lønn, feriepenger og pensjon. Satsen avhenger av hvilken sone kommunen bedriften ligger i (fra 0 % i sone 5 til 14,1 % i sone 1).':
    'Payroll contribution paid by employers to the National Insurance Scheme on salaries, holiday pay, and pensions. The rate depends on the municipality’s geographic zone (from 0% in Zone 5 to 14.1% in Zone 1).',
  'Med 50 000 kr i bruttolønn i sone 1 (14,1 %) beregner Myntos 7 050 kr i arbeidsgiveravgift på 5400 / 2770.':
    "On NOK 50,000 gross salary in Zone 1 (14.1%), Myntos calculates NOK 7,050 in employer's NIC on 5400 / 2770.",

  'Skatten arbeidsgiver trekker fra den ansattes bruttolønn etter skattekortet og betaler videre til Skatteetaten. Fra 1. januar 2026 er skattetrekkskonto (1950) avskaffet: trekket betales direkte til Skatteetaten senest første virkedag etter lønnsutbetaling.':
    'Income tax withheld by the employer from an employee’s gross salary according to their tax card and remitted to Skatteetaten. From 1 January 2026 the tax withholding bank account (1950) is abolished: withheld tax is paid directly to Skatteetaten no later than the first business day after payday.',
  'Trukket skatt bokføres som kortsiktig gjeld på 2600 Forskuddstrekk fram til den betales til Skatteetatens konto 7694 05 24802.':
    'Withheld tax is booked as a short-term liability on 2600 Withholding tax until paid to Skatteetaten account 7694 05 24802.',

  'Lovpålagt oppsparing til ferie på minst 10,2 % (eller 12 % ved fem ukers ferie) av feriepengegrunnlaget fra året før. Kostnadsføres og avsettes løpende på 5020 / 2940 ved hver lønnskjøring.':
    'Statutory holiday pay accrual of at least 10.2% (or 12% for five weeks of holiday) of the previous year’s qualifying earnings. Expensed and accrued continuously on 5020 / 2940 with every payroll run.',
  'En ansatt som tjener 500 000 kr i år opptjener 51 000 kr (10,2 %) eller 60 000 kr (12 %) i feriepenger til neste år.':
    'An employee earning NOK 500,000 this year accrues NOK 51,000 (10.2%) or NOK 60,000 (12%) in holiday pay for next year.',

  'Lovpålagt pensjonssparing arbeidsgiver betaler for ansatte (minst 2 % av lønn fra første krone for foretak som omfattes av OTP-loven). Bokføres på 5940.':
    'Mandatory pension contributions paid by the employer for employees (at least 2% of salary from the first krone for businesses covered by the OTP Act). Posted to 5940.',
  'Har bedriften ansatte som utløser OTP-plikt, settes prosentsatsen på /lonn/ slik at pensjon og AGA på pensjon føres automatisk.':
    "If your company has employees subject to OTP, configure the percentage on /lonn/ so pension and employer's NIC on pension are posted automatically.",

  Representasjon: 'Client entertainment (representasjon)',
  'Tiltak som retter seg utad mot personer som ikke er knyttet til bedriften (kunder, leverandører, forretningsforbindelser), typisk mat og drikke på restaurant. Som hovedregel uten skattefradrag og alltid uten mva-fradrag.':
    'Hospitality directed externally toward people outside the company (clients, suppliers, business contacts), typically restaurant meals and drinks. Generally non-deductible for tax and never deductible for VAT.',
  'En kundemiddag på 2 400 kr med vin føres på 7360 med mva-kode 0 og deltakerliste på bilaget.':
    'A NOK 2,400 client dinner with wine is posted to 7360 with VAT code 0 and an attendee list attached to the voucher.',

  Periodelås: 'Period lock (periodelås)',
  'En lås du setter på en avsluttet måned (for eksempel etter bankavstemming eller mva-termin) slik at ingen ved et uhell kan bokføre eller endre bilag bakover i tid.':
    'A lock placed on a completed month (e.g. after bank reconciliation or a VAT period) so no one can accidentally post or alter vouchers retroactively.',
  'På /perioder/ kan administrator eller eier låse avstemte måneder og inspisere den kronologiske hendelsesloggen.':
    'On /perioder/, an administrator or owner can lock reconciled months and inspect the chronological event log.',

  'Likviditet og kontantstrøm': 'Liquidity and cash flow',
  'Bedriftens evne til å betale regninger etter hvert som de forfaller. Godt overskudd i resultatregnskapet betyr ikke automatisk penger på konto hvis kundene betaler sent eller du har mye bundet i varelager.':
    'The company’s ability to pay bills as they fall due. Strong profit on the income statement does not automatically mean cash in the bank if customers pay late or cash is tied up in inventory.',
  'På oversikten (/) og /analyse/ ser du både kontantstrøm (inn og ut av banken) og driftsresultat side ved side.':
    'On the overview (/) and /analyse/, you see both cash flow (in and out of the bank) and operating profit side by side.',

  // --- Help article titles: mixed Norwegian/KI/e-mail terms translated into clean English ---
  'Confirm your e-mail address': 'Confirm your email address',
  'Move to Myntos from DNB Regnskap, SpareBank 1, Visma or another program':
    'Move to Myntos from DNB Regnskap, SpareBank 1, Visma, or another program',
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
  'Dismiss a finding from KI-revisor': 'Dismiss a finding from the AI auditor',
  'Run a deep KI analysis of a period': 'Run a deep AI analysis of a period',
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
  'See how the business is going, month by month': 'See how the business is going, month by month',
  'Add a company logo to invoices': 'Add a company logo to invoices',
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
  'How invoice numbers work': 'How invoice numbers work',
  'Invoice in a foreign currency': 'Invoice in a foreign currency',
  'Issue an invoice': 'Issue an invoice',
  'Issue an invoice or quote in English': 'Issue an invoice or quote in English',
  'Manage inventory, purchase orders, and stocktaking':
    'Manage inventory, purchase orders, and stocktaking',
  'Manage products and services': 'Manage products and services',
  'Pay a supplier invoice': 'Pay a supplier invoice',
  'Receive and book an e-invoice (EHF)': 'Receive and book an e-invoice (EHF)',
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
  'Download an imported bank statement': 'Download an imported bank statement',
  'Export an ISO 20022 pain.001 payment file': 'Export an ISO 20022 pain.001 payment file',
  'Get a camt.053 file from the bank': 'Get a camt.053 file from the bank',
  'Handle an invoice payment in the bank': 'Handle an invoice payment in the bank',
  'Import a bank statement': 'Import a bank statement',
  'Import OCR Giro and camt.054 KID payments': 'Import OCR Giro and camt.054 KID payments',
  'Match a bank line to a voucher': 'Match a bank line to a voucher',
  'Match one bank line to multiple invoices': 'Match one bank line to multiple invoices',
  'Pay a supplier invoice from a bank line': 'Pay a supplier invoice from a bank line',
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
  'Book a loan drawdown, instalments, and interest':
    'Book a loan drawdown, instalments, and interest',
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
};

const PATTERNS: readonly PatternRule[] = [
  {
    pattern: /^Kopier kontonummer (\d+)$/,
    replace: 'Copy account number $1',
  },
  {
    pattern: /^Kopiert (\d+)$/,
    replace: 'Copied $1',
  },
  {
    pattern: /^Kopier (\d+)$/,
    replace: 'Copy $1',
  },
  {
    pattern: /^(\d+) kontoer$/,
    replace: '$1 accounts',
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
    pattern: /^Åpne (\/.*)$/,
    replace: 'Open $1',
  },
  {
    pattern: /^(.+?) \((\d+)\)$/,
    replace: (match, label, count) => {
      const translated = HELP_TOPIC_LABELS[label];
      return translated ? `${translated} (${count})` : match;
    },
  },
  {
    pattern: /^(\d{4}) (.+)$/,
    replace: (match, accountNumber, description) => {
      const translated = ACCOUNT_DESCRIPTIONS[description];
      return translated ? `${accountNumber} ${translated}` : match;
    },
  },
];

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
