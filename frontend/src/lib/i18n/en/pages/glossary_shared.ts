import type { PatternRule } from '../../types';

/**
 * Shared English translations for all 41 Regnskapsordbok glossary entries
 * (backend/src/myntos/domain/kontohjelp/catalogue.py and frontend/src/data/ordbok.ts).
 *
 * Imported by both `company_admin_kontohjelp.ts` (/kontohjelp/) and
 * `public_ordbok.ts` (/ordbok/*) so the two bundles stay identical with zero duplication.
 */

export const GLOSSARY_TERM_TITLES_EN: Record<string, string> = {
  'Debet og kredit': 'Debit and credit',
  'Dobbel bokføring': 'Double-entry bookkeeping',
  Bilag: 'Voucher',
  Hovedbok: 'General ledger',
  Saldobalanse: 'Trial balance',
  Resultatregnskap: 'Income statement',
  Balanse: 'Balance sheet',
  Egenkapital: 'Equity',
  'Eiendeler (aktiva)': 'Assets (eiendeler / aktiva)',
  'Gjeld (passiva)': 'Liabilities (gjeld / passiva)',
  'Omløpsmidler og anleggsmidler': 'Current assets and fixed assets',
  'Merverdiavgift (MVA)': 'Value-added tax (VAT)',
  'MVA-grense og mva-registrering (50 000 kr)': 'VAT threshold and registration (NOK 50,000)',
  'Utgående mva': 'Output VAT',
  'Inngående mva': 'Input VAT',
  'Omvendt avgiftsplikt (snudd avregning)': 'Reverse-charge VAT',
  'Mva-melding': 'VAT return',
  'Kontoplan og NS 4102': 'Chart of accounts and NS 4102',
  'Reskontro (kunde- og leverandørspesifikasjon)': 'Sub-ledger / Reskontro (customer and supplier ledger)',
  Kundefordringer: 'Accounts receivable',
  Leverandørgjeld: 'Accounts payable',
  Kreditnota: 'Credit note',
  'EHF og Peppol': 'EHF and Peppol',
  Periodisering: 'Accruals (periodisering)',
  Aktivering: 'Capitalisation (aktivering)',
  'Avskrivning og saldoavskrivning': 'Depreciation and declining-balance tax depreciation (saldo)',
  'Inngående balanse (IB)': 'Opening balance (IB)',
  Årsavslutning: 'Year-end closing',
  'Skattemelding og næringsspesifikasjon': 'Tax return and business specification',
  'Årsregnskap (RR-0002)': 'Annual accounts (RR-0002)',
  'Aksjonærregisteroppgaven (RF-1086)': 'Shareholder register statement (RF-1086)',
  'SAF-T Financial': 'SAF-T Financial',
  Bankavstemming: 'Bank reconciliation',
  'A-melding': 'A-melding',
  'Arbeidsgiveravgift (AGA)': "Employer's national insurance contribution (AGA)",
  Forskuddstrekk: 'Withholding tax',
  Feriepenger: 'Holiday pay',
  'Obligatorisk tjenestepensjon (OTP)': 'Mandatory occupational pension (OTP)',
  Representasjon: 'Client entertainment (representasjon)',
  Periodelås: 'Period lock (periodelås)',
  'Likviditet og kontantstrøm': 'Liquidity and cash flow',
};

export const GLOSSARY_SHARED_EXACT: Record<string, string> = {
  // Non-common glossary titles (the 21 titles identical to EN_COMMON.exact and the 2
  // Altinn/public-shared titles live in EN_COMMON / PUBLIC_SHARED_EXACT / ALTINN_RESOURCE_LABELS_EN).
  Bilag: 'Voucher',
  Periodisering: 'Accruals (periodisering)',
  'SAF-T Financial': 'SAF-T Financial',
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
    'The supporting documentation evidencing a bookkeeping transaction, such as a receipt, invoice, bank statement, or payslip. Under the Norwegian Bookkeeping Act, primary documentation must be retained for five years, and posted vouchers cannot be deleted, only reversed.',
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

  'MVA-grense og mva-registrering (50 000 kr)': 'VAT threshold and registration (NOK 50,000)',
  'Ordinær registreringsgrense i Merverdiavgiftsregisteret er 50 000 kr i avgiftspliktig omsetning (eks. mva) i løpet av en rullerende 12-månedersperiode (140 000 kr for veldedige og allmennyttige organisasjoner). Beløpsgrensen på 250 000 kr (inkl. mva) gjelder kun forhåndsregistrering ved betydelige anskaffelser før 50 000 kr er nådd, ikke den ordinære mva-grensen.':
    'The standard registration threshold for the Norwegian VAT Register is NOK 50,000 in VAT-liable turnover (excl. VAT) over a rolling 12-month period (NOK 140,000 for charitable and non-profit organisations). The NOK 250,000 (incl. VAT) limit applies only to pre-registration for major acquisitions before reaching NOK 50,000, not the standard VAT threshold.',
  'Når omsetningen passerer 50 000 kr innen 12 måneder, registrerer du virksomheten hos Skatteetaten, etterfakturerer mva på fakturaen som krysset grensen og setter «Mva-registrert fra» på /mva/.':
    'Once turnover exceeds NOK 50,000 within 12 months, register with Skatteetaten, retroactively invoice VAT on the invoice that crossed the threshold, and set "VAT-registered from" on /mva/.',

  'Merverdiavgiften du legger på når du selger varer og tjenester til kundene dine. Bokføres på konto 2700 som gjeld til staten fram til mva-oppgjøret.':
    'The VAT you add when selling goods and services to customers. Posted to account 2700 as a liability to the state until VAT settlement.',
  'Merverdiavgiften du legger på når du selger varer og tjenester til kundene dine. Alle avgiftssatser (25 %, 15 %, 12 %, 11,11 %) bokføres samlet på konto 2700 med eksakt SAF-T mva-kode på hver linje (ikke egne underkontoer per sats) fram til mva-oppgjøret på 2740.':
    'The VAT you add when selling goods and services to customers. All VAT rates (25%, 15%, 12%, 11.11%) are posted together on account 2700 with the exact SAF-T VAT code on each line (not separate sub-accounts per rate) until VAT settlement on 2740.',
  'Utsteder du en faktura på 12 500 kr inkl. 25 % mva, bokføres 10 000 kr som salgsinntekt (3000) og 2 500 kr som utgående mva (2700).':
    'When you issue an invoice for NOK 12,500 incl. 25% VAT, NOK 10,000 is posted as sales revenue (3000) and NOK 2,500 as output VAT (2700).',

  'Merverdiavgiften du betaler når du kjøper varer og tjenester til avgiftspliktig drift. Bokføres på konto 2710 og trekkes fra utgående mva i mva-meldingen.':
    'The VAT you pay when purchasing goods and services for VAT-liable operations. Posted to account 2710 and deducted from output VAT on the VAT return.',
  'Merverdiavgiften du betaler når du kjøper varer og tjenester til avgiftspliktig drift. Alle satser bokføres samlet på konto 2710 med eksakt SAF-T mva-kode på hver linje (ikke egne underkontoer som 2713/2714) og trekkes fra utgående mva i mva-meldingen.':
    'The VAT you pay when purchasing goods and services for VAT-liable operations. All rates are posted together on account 2710 with the exact SAF-T VAT code on each line (not separate sub-accounts such as 2713/2714) and deducted from output VAT on the VAT return.',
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

  'Årlig innrapportering til Skatteetaten innen 31. mai. Næringsspesifikasjonen oversetter kontoplanen din til Skatteetatens standardposter for resultat, balanse og skatteberegning.':
    'Annual filing to Skatteetaten due by 31 May. The business specification (næringsspesifikasjon) maps your chart of accounts to Skatteetaten’s standard income statement, balance sheet, and tax calculation items.',
  'Når året er lukket på /arsavslutning/, bygger /skattemelding/ hele meldingen for både AS og ENK og sender den direkte via Altinn.':
    'Once the year is closed on /arsavslutning/, /skattemelding/ builds the full return for both AS and ENK and submits it directly via Altinn.',

  'Offentlig regnskap som alle aksjeselskaper (AS) må sende inn til Regnskapsregisteret i Brønnøysund innen 31. juli. Inneholder resultatregnskap, balanse og obligatoriske noter.':
    'Public financial statements that every Norwegian AS must submit to Regnskapsregisteret in Brønnøysund by 31 July. Contains the income statement, balance sheet, and mandatory notes.',
  'På /aarsregnskap/ genererer Myntos noter for små foretak, styre- og generalforsamlingsprotokoll og sender RR-0002 via Altinn 3.':
    'On /aarsregnskap/, Myntos generates small-enterprise notes, board and general meeting minutes, and files RR-0002 via Altinn 3.',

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
  'Tiltak som retter seg utad mot personer som ikke er knyttet til bedriften (kunder, leverandører, forretningsforbindelser), typisk mat og drikke på restaurant. Som hovedregel uten skattefradrag (unntatt beskjeden bevertning uten brennevin, inntil 592 kr per person i 2026 og 608 kr per person i 2027) og alltid uten mva-fradrag.':
    'Hospitality directed externally toward people outside the company (clients, suppliers, business contacts), typically restaurant meals and drinks. Generally non-deductible for tax (except modest catering without spirits, up to NOK 592 per person in 2026 and NOK 608 per person in 2027) and never deductible for VAT.',
  'En kundemiddag på 2 400 kr med vin føres på 7360 med mva-kode 0 og deltakerliste på bilaget.':
    'A NOK 2,400 client dinner with wine is posted to 7360 with VAT code 0 and an attendee list attached to the voucher.',
  'En kundemiddag på 2 400 kr med vin føres på 7360 med mva-kode 0 og deltakerliste med navn, bedrift og formål på bilaget.':
    'A NOK 2,400 client dinner with wine is posted to 7360 with VAT code 0 and an attendee list with names, company, and purpose attached to the voucher.',

  Periodelås: 'Period lock (periodelås)',
  'En lås du setter på en avsluttet måned (for eksempel etter bankavstemming eller mva-termin) slik at ingen ved et uhell kan bokføre eller endre bilag bakover i tid.':
    'A lock placed on a completed month (e.g. after bank reconciliation or a VAT period) so no one can accidentally post or alter vouchers retroactively.',
  'På /perioder/ kan administrator, regnskapsfører eller eier låse avstemte måneder og inspisere den kronologiske hendelsesloggen.':
    'On /perioder/, an administrator, accountant, or owner can lock reconciled months and inspect the chronological event log.',

  'Likviditet og kontantstrøm': 'Liquidity and cash flow',
  'Bedriftens evne til å betale regninger etter hvert som de forfaller. Godt overskudd i resultatregnskapet betyr ikke automatisk penger på konto hvis kundene betaler sent eller du har mye bundet i varelager.':
    'The company’s ability to pay bills as they fall due. Strong profit on the income statement does not automatically mean cash in the bank if customers pay late or cash is tied up in inventory.',
  'På oversikten (/) og /analyse/ ser du både kontantstrøm (inn og ut av banken) og driftsresultat side ved side.':
    'On the overview (/) and /analyse/, you see both cash flow (in and out of the bank) and operating profit side by side.',
};

export const GLOSSARY_SHARED_PATTERNS: readonly PatternRule[] = [
  {
    pattern:
      /^Tiltak som retter seg utad mot personer som ikke er knyttet til bedriften \(kunder, leverandører, forretningsforbindelser\), typisk mat og drikke på restaurant\. Som hovedregel uten skattefradrag \(unntatt beskjeden bevertning uten brennevin, inntil (\d+) kr per person i (\d{4}) og (\d+) kr per person i (\d{4})\) og alltid uten mva-fradrag\.$/,
    replace:
      'Hospitality directed externally toward people outside the company (clients, suppliers, business contacts), typically restaurant meals and drinks. Generally non-deductible for tax (except modest catering without spirits, up to NOK $1 per person in $2 and NOK $3 per person in $4) and never deductible for VAT.',
  },
];
