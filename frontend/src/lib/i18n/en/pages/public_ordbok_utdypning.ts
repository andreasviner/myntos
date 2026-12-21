/**
 * English translations for the enriched `/ordbok/<slug>/` glossary reference
 * pages (`data/ordbok_utdypning.ts`).
 */

import type { TranslationBundle } from '../../types';

const EXACT: Record<string, string> = {
  // Shared labels on /ordbok/<slug>/
  'Typiske kontoer i NS 4102': 'Typical NS 4102 accounts',
  'Regler og praktiske tips': 'Rules and practical tips',
  'Tips i praksis:': 'Practical tip:',
  '0 kr for alltid for både AS og ENK (enkeltmannsforetak), uten kort og uten bindingstid.':
    'NOK 0 forever for both AS and ENK (sole proprietorships), with no card and no lock-in.',

  // Account pills
  '1000–1999 Eiendeler': '1000–1999 Assets',
  '1200 Maskiner og anlegg': '1200 Machinery and plant',
  '1200–1299 Driftsmidler': '1200–1299 Fixed assets',
  '1230 Biler': '1230 Vehicles',
  '1280 Kontormaskiner': '1280 Office computers',
  '1460 Varelager': '1460 Inventory',
  '1580 Avsetning tap på fordringer': '1580 Allowance for bad debts',
  '1700 Forskuddsbetalt kostnad': '1700 Prepaid expense',
  '2000–2999 Egenkapital og gjeld': '2000–2999 Equity and liabilities',
  '2020 Overkurs': '2020 Share premium',
  '2060 Privatuttak (ENK)': '2060 Owner drawings (ENK)',
  '2500 Betalbar skatt, ikke utlignet': '2500 Tax payable, not assessed',
  '2600 Forskuddstrekk': '2600 Withholding tax',
  '2700 Utgående mva': '2700 Output VAT',
  '2700 Utgående mva høy sats': '2700 Output VAT standard rate',
  '2701 Utgående mva middels sats': '2701 Output VAT medium rate',
  '2702 Utgående mva lav sats': '2702 Output VAT low rate',
  '2710 Inngående mva': '2710 Input VAT',
  '2710 Inngående mva høy sats': '2710 Input VAT standard rate',
  '2711 Inngående mva middels sats': '2711 Input VAT medium rate',
  '2712 Inngående mva lav sats': '2712 Input VAT low rate',
  '2740 Oppgjørskonto mva': '2740 VAT settlement account',
  '2780 Påløpt AGA': '2780 Accrued employer NIC',
  '2780 Påløpt AGA på feriepenger': '2780 Accrued employer NIC on holiday pay',
  '2950 Påløpt pensjon': '2950 Accrued pension',
  '2960 Påløpt kostnad': '2960 Accrued expense',
  '3000 Salgsinntekt': '3000 Sales revenue',
  '3000 Salgsinntekt avgiftspliktig': '3000 Taxable sales revenue',
  '3000–3999 Driftsinntekter': '3000–3999 Operating revenue',
  '3000–8999 Resultat': '3000–8999 Profit and loss',
  '3100 Salgsinntekt avgiftsfri': '3100 VAT-exempt sales revenue',
  '4000–7999 Driftskostnader': '4000–7999 Operating expenses',
  '5000 Lønn': '5000 Salaries',
  '5020 Feriepenger': '5020 Holiday pay',
  '5940 Pensjonskostnad (OTP)': '5940 Mandatory pension expense (OTP)',
  '6010 Avskrivning på driftsmidler': '6010 Depreciation of fixed assets',
  '6810 Datakostnad': '6810 IT and software expense',
  '8000–8999 Finans og skatt': '8000–8999 Finance and tax',
  '8960 Overføring annen egenkapital': '8960 Transfer to retained earnings',

  // Contextual links
  'Søk etter riktig NS 4102-konto i Kontohjelp': 'Search for the right NS 4102 account in Account Help',
  'Se hvordan Myntos fører bilag gratis': 'See how Myntos posts receipts for free',
  'Les om bilag og kontantstrøm i Myntos': 'Read about receipts and cash flow in Myntos',
  'Se flytteguidene fra andre programmer': 'See migration guides from other programs',
  'Sammenlign lønn og utbytte i kalkulatoren': 'Compare salary vs. dividend in the calculator',
  'Beregn mva raskt i vår gratis MVA-kalkulator': 'Calculate VAT quickly in our free VAT calculator',
  'Legg til eller trekk ut mva i MVA-kalkulatoren': 'Add or extract VAT in the VAT calculator',
  'Les guiden vår om VOEC og import-mva': 'Read our guide on VOEC and import VAT',
  'Se hvordan mva-melding fungerer i Myntos': 'See how VAT returns work in Myntos',
  'Søk i hele NS 4102-kontoplanen i Kontohjelp': 'Search the full NS 4102 chart in Account Help',
  'Slik setter du opp OCR og KID i banken': 'How to set up OCR and KID in your bank',
  'Se gratis regnskapsprogrammer klare for 2027-EHF': 'See free accounting programs ready for 2027 EHF',
  'Slik flytter du regnskapet med SAF-T': 'How to migrate your books with SAF-T',
  'Sammenlign ENK og AS i kalkulatoren': 'Compare ENK and AS in the calculator',
  'Se alt som er gratis for AS i Myntos': 'See everything free for AS in Myntos',
  'Se hvordan du flytter regnskapet via SAF-T': 'See how to move your books via SAF-T',
  'Se hva norske banker tar for bedriftskonto og integrasjon':
    'See what Norwegian banks charge for business accounts and feeds',
  'Beregn total lønnskostnad i kalkulatoren': 'Calculate total payroll cost in the calculator',
  'Regn ut AGA og total lønnskostnad (2026)': 'Calculate employer NIC and total payroll cost (2026)',

  // Term-specific rules, tips, and Myntos workflows (all 41 terms)
  'Bokføringsloven krever at hvert bilag føres etter prinsippet om dobbel bokføring, slik at summen av debet alltid er lik summen av kredit. Utgifter og eiendeler føres normalt til debet når de øker, mens inntekter, gjeld og egenkapital øker på kredit.':
    'The Norwegian Bookkeeping Act requires every voucher to follow double-entry bookkeeping so total debits always equal total credits. Expenses and assets increase on debit, while revenue, liabilities, and equity increase on credit.',
  'Hvis bankinnskuddet (1920) øker, skal 1920 på debet; går penger ut av banken, skal 1920 på kredit. Det er den raskeste kontrollen når du er usikker på fortegnet i et manuelt bilag.':
    'If your bank balance (1920) goes up, debit 1920; if cash leaves the bank, credit 1920. That is the fastest sanity check whenever you are unsure of the sign on a manual journal entry.',
  'I Myntos velger du bare betalingstype på kontantstrømmen, så bygges debet- og kreditlinjene automatisk i bakgrunnen. Trenger du å føre debet og kredit direkte, har du fullt manuelt bilag med balansesjekk til 0 kr.':
    'In Myntos you simply choose a payment category on cash flow and debit/credit lines are built automatically behind the scenes. Whenever you want direct debit/credit control, full manual vouchers with balance checks are NOK 0.',

  'Alle bokføringspliktige virksomheter i Norge må føre regnskapet med dobbel bokføring, som sikrer full sporbarhet mellom resultatregnskap og balanse og forhindrer ensidige feilføringer.':
    'Every bookkeeping-obligated business in Norway must keep double-entry books, ensuring full traceability between profit and loss and the balance sheet and preventing one-sided posting errors.',
  'Et enkelt regneark uten motkonto fanger sjelden opp manglende mva eller åpne fordringer. Med et ekte regnskapsprogram får du automatisk dobbel bokføring selv når du bare registrerer en kvittering.':
    'A simple spreadsheet without offset accounts rarely catches missing VAT or open receivables. With real accounting software you get automatic double-entry bookkeeping even when you only snap a receipt.',
  'Myntos fører ekte dobbel bokføring etter NS 4102 på hvert eneste bilag, faktura, lønnskjøring og mva-oppgjør til 0 kr for alltid, med uforanderlige bilag og rettelse via motpostering.':
    'Myntos posts genuine NS 4102 double-entry bookkeeping on every voucher, invoice, payroll run, and VAT return at NOK 0 forever, with immutable vouchers corrected via reversal entries.',

  'Etter bokføringsloven § 13 skal primærdokumentasjon (fakturaer, kvitteringer, bankbilag og lønnsslipper) oppbevares ordnet og sikret mot endring i minst fem år etter regnskapsårets slutt.':
    'Under § 13 of the Bookkeeping Act, primary documentation (invoices, receipts, bank vouchers, and payslips) must be stored in an orderly, tamper-resistant archive for at least five years after the financial year ends.',
  'En kortterminal-slipp alene er sjelden nok som bilag: kvitteringen må vise selger, dato, hva som er kjøpt, beløp og spesifisert merverdiavgift. Ta bilde med en gang før termopapiret falmer.':
    'A card-terminal slip alone is rarely sufficient documentation: the receipt must show seller, date, items purchased, total amount, and specified VAT. Photograph thermal receipts right away before they fade.',
  'Bilagsarkivet i Myntos er append-only med SHA-256-sjekksum og lagres i EU/EØS til 0 kr uten bilagsgrense. Innebygd KI «Lite» leser kvitteringer og PDF-er og foreslår mva og konto før du bekrefter.':
    'Myntos’s receipt archive is append-only with SHA-256 checksums stored in the EU/EEA at NOK 0 with no voucher limit. Built-in "Lite" AI reads receipts and PDFs and proposes VAT and account before you confirm.',

  'Bokføringsloven § 5 krever at regnskapet kan skrive ut fullstendig kontospesifikasjon (hovedbok) som viser inngående saldo, alle enkelttransaksjoner med bilagsnummer og dato, og utgående saldo per konto.':
    'Section 5 of the Bookkeeping Act requires a complete general ledger showing opening balance, every individual transaction with voucher number and date, and closing balance per account.',
  'Når et tall i resultatregnskapet ser rart ut, klikk deg alltid ned i hovedboken for den kontoen. Der oppdager du raskt om et bilag har havnet på feil dato, dobbelt eller med feil mva-kode.':
    'Whenever a figure on your profit and loss looks off, drill down into the general ledger for that account. You will quickly spot a misdated voucher, duplicate posting, or wrong VAT code.',
  'Under Regnskap i Myntos får du full hovedbok med filtrering på konto, periode og avdeling, pluss eksport til PDF, Excel/CSV og SAF-T v1.30/v1.40 til 0 kr.':
    'Under Accounting in Myntos you get the full general ledger with filters for account, period, and department, plus export to PDF, Excel/CSV, and SAF-T v1.30/v1.40 at NOK 0.',

  'Saldobalansen (ofte kalt saldoutskrift per konto) oppsummerer alle aktive regnskapskontoer for en periode og skal alltid gå i null totalt (sum debet lik sum kredit). Den danner grunnlaget for både resultat, balanse og inngående balanse ved programbytte.':
    'The trial balance (often called an account balance statement) summarises every active account for a period and must always net to zero (total debits equal total credits). It underpins profit and loss, the balance sheet, and opening balances when switching software.',
  'Sjekk alltid saldobalansen før årsavslutning: se etter unormale minustall på bankkonto, åpne interimskontoer eller gamle saldoer på 2740 Oppgjørskonto mva som burde vært nullstilt.':
    'Always inspect the trial balance before year-end closing: look for unexpected negative bank balances, uncleared suspense accounts, or old balances on 2740 VAT settlement that should have cleared.',
  'Myntos genererer saldobalanse i sanntid med eksport til PDF og Excel/CSV, og lar deg importere saldobalanse eller komplette SAF-T-filer fra tidligere regnskapsprogram gratis.':
    'Myntos generates real-time trial balances with PDF and Excel/CSV export, and lets you import trial balances or full SAF-T files from your previous accounting program for free.',

  'Resultatregnskapet viser inntekter og kostnader opptjent og påløpt i perioden (regnskapsprinsippet), ikke nødvendigvis når pengene kom inn eller ut av banken. Alle aksjeselskaper må sende resultatregnskapet inn med årsregnskapet (RR-0002).':
    'The income statement shows revenues earned and expenses incurred during the period (accrual basis), not necessarily when cash moved in or out of the bank. Every limited company (AS) must file it with annual accounts (RR-0002).',
  'Husk at nedbetaling av låneavdrag og kjøp av varige driftsmidler over 30 000 kr påvirker balansen, ikke resultatregnskapet direkte. Det er derfor overskudd og bankkonto sjelden viser samme beløp.':
    'Remember that loan principal repayments and fixed-asset purchases above NOK 30,000 hit the balance sheet rather than profit and loss directly. That is why net profit and bank balance rarely match.',
  'Myntos viser oppdatert resultatregnskap per måned, kvartal eller år med sammenligning mot fjoråret og budsjett, og overfører tallene direkte til skattemelding og årsregnskap til 0 kr.':
    'Myntos shows live profit and loss by month, quarter, or year compared with prior year and budget, carrying figures straight into tax returns and annual accounts at NOK 0.',

  'Balansen viser selskapets finansielle stilling på balansedagen (normalt 31. desember) og følger regnskapsligningen Eiendeler = Egenkapital + Gjeld. For aksjeselskaper inngår balansen i det offentlige årsregnskapet til Brønnøysundregistrene.':
    'The balance sheet shows the company’s financial position on the balance-sheet date (typically 31 December), satisfying Assets = Equity + Liabilities. For AS companies it forms part of public annual accounts filed to Brønnøysundregistrene.',
  'Avstem alltid hver eneste balansekonto ved årsslutt: bank (1920) mot årsoppgave, kundefordringer (1500) og leverandørgjeld (2400) mot reskontro, og lån (2220) mot bankens årsoppgave.':
    'Always reconcile every balance-sheet account at year-end: bank (1920) against the annual bank statement, receivables (1500) and payables (2400) against subledgers, and loans (2220) against the lender’s year-end statement.',
  'I Myntos oppdateres balansen ved hvert bokført bilag og kontrolleres mot skattemelding og årsregnskap (RR-0002) automatisk, helt gratis for både AS, ENK og holdingselskaper.':
    'In Myntos the balance sheet updates on every posted voucher and reconciles automatically against tax returns and annual accounts (RR-0002) at NOK 0 for AS, ENK, and holding companies.',

  'Et aksjeselskap må ha minst 30 000 kr i aksjekapital ved stiftelse, og aksjeloven § 3-4 krever at selskapet til enhver tid har forsvarlig egenkapital og likviditet. Dersom egenkapitalen blir tapt, har styret handleplikt etter § 3-5.':
    'A Norwegian limited company (AS) requires at least NOK 30,000 in share capital on incorporation, and Limited Liability Companies Act § 3-4 requires adequate equity and liquidity at all times. If equity is lost, the board has a statutory duty to act under § 3-5.',
  'I et enkeltpersonforetak (ENK / enkeltmannsforetak) finnes ikke aksjekapital: eierens innskudd og private uttak føres direkte mot egenkapitalkontoer i 2055/2060-serien.':
    'A sole proprietorship (ENK) has no share capital: owner contributions and personal drawings are posted directly to equity accounts in the 2055/2060 range.',
  'Myntos håndterer både AS-egenkapital (aksjekapital, overkurs, utbytte og disponering i årsavslutningen) og ENK-egenkapital (privatuttak og innskudd) automatisk til 0 kr.':
    'Myntos handles both AS equity (share capital, share premium, dividends, and year-end allocation) and ENK equity (private drawings and deposits) automatically at NOK 0.',

  'Eiendeler (aktiva) skal klassifiseres i balansen som enten anleggsmidler (til varig eie eller bruk) eller omløpsmidler (kontanter, fordringer og varelager). Regnskapsloven krever at eiendeler verdsettes forsiktig og nedskrives ved varig verdifall.':
    'Assets must be classified on the balance sheet as either fixed assets (held for lasting ownership or use) or current assets (cash, receivables, and inventory). The Accounting Act requires prudent valuation and write-downs on permanent impairment.',
  'Hold bankkontoen til bedriften (1920) strengt atskilt fra privatkontoen din. Blandet privat- og bedriftskonto gjør bankavstemmingen tidkrevende og skaper rot i eiendelene.':
    'Keep the company bank account (1920) strictly separate from your personal account. Mixing personal and business funds slows down reconciliation and muddies your asset balances.',
  'Myntos holder oversikt over bankkontoer, kundefordringer, varelager, verdipapirer og anleggsmidler i samme balanse og bygger notene til årsregnskapet automatisk til 0 kr.':
    'Myntos tracks bank accounts, receivables, inventory, securities, and fixed assets in one balance sheet and builds annual-account notes automatically at NOK 0.',

  'Gjeld (passiva) deles i langsiktig gjeld (forfall mer enn ett år frem, som banklån) og kortsiktig gjeld (leverandørgjeld, skyldig mva, forskuddstrekk, arbeidsgiveravgift og feriepenger).':
    'Liabilities are split into long-term debt (maturing more than one year ahead, such as bank loans) and current liabilities (accounts payable, VAT owed, withholding tax, employer NIC, and holiday pay).',
  'Betal forskuddstrekk og skyldig mva i tide: dette er betrodde midler til staten, ikke driftskapital. Sett gjerne av mva og skatt på egen sparekonto i banken etter hver innbetaling.':
    'Pay withholding tax and VAT on time: these are funds held in trust for the state, not working capital. Consider setting VAT and tax aside in a dedicated bank savings account after each customer payment.',
  'Myntos beregner skyldig mva, forskuddstrekk, arbeidsgiveravgift, feriepenger og betalbare leverandørfakturaer fortløpende, og varsler om kommende forfall på oversikten til 0 kr.':
    'Myntos tracks VAT owed, withholding tax, employer NIC, holiday pay, and supplier payables continuously, surfacing upcoming due dates on your overview at NOK 0.',

  'Skillet mellom omløpsmidler og anleggsmidler følger regnskapsloven § 5-1: eiendeler bestemt til varig eie eller bruk er anleggsmidler (avskrives over levetiden), mens øvrige eiendeler er omløpsmidler.':
    'The distinction between current and fixed assets follows Accounting Act § 5-1: assets intended for lasting ownership or use are fixed assets (depreciated over useful life), while other assets are current assets.',
  'Et innkjøp under 30 000 kr (eks. mva) eller med levetid under tre år kan normalt kostnadsføres direkte i kjøpsåret i stedet for å føres som anleggsmiddel.':
    'A purchase below NOK 30,000 (excl. VAT) or with a useful life under three years can normally be expensed immediately in the purchase year rather than capitalised.',
  'I Myntos registrerer du varige driftsmidler i anleggsregisteret med saldoavskrivning, mens bank, varelager og kundefordringer følges automatisk som omløpsmidler til 0 kr.':
    'In Myntos you register lasting equipment in the fixed-asset register with declining-balance depreciation, while bank, inventory, and receivables are tracked automatically as current assets at NOK 0.',

  'Merverdiavgiftsloven fastsetter 25 % som alminnelig sats (mva-kode 1 og 3), 15 % på næringsmidler (11 og 31) og 12 % på persontransport, overnatting og kinobilletter (13 og 33). Fritatt, unntatt og utenlandsk mva føres med egne mva-koder (blant annet 0, 5, 6, 81 og 86).':
    'The Norwegian VAT Act sets 25% as the standard rate (VAT codes 1 and 3), 15% for food (11 and 31), and 12% for passenger transport, accommodation, and cinema tickets (13 and 33). Zero-rated, exempt, and cross-border VAT use dedicated VAT codes (including 0, 5, 6, 81, and 86).',
  'Legg aldri mva på en faktura før bedriften faktisk er registrert i Merverdiavgiftsregisteret (eller har nådd grensen på 50 000 kr). Før registrering har du heller ikke fradrag for inngående mva på kjøp.':
    'Never charge VAT on an invoice before the business is registered in the VAT Register (or has crossed the NOK 50,000 threshold). Before registration you also cannot deduct input VAT on purchases.',
  'Myntos har datostyrte SAF-T mva-koder som låses på bilagslinjen, regner ut netto mva automatisk og leverer mva-meldingen direkte til Skatteetaten via Altinn til 0 kr.':
    'Myntos uses date-dependent SAF-T VAT codes locked onto each voucher line, calculates net VAT automatically, and submits the VAT return straight to Skatteetaten via Altinn at NOK 0.',

  'Du blir mva-pliktig idet avgiftspliktig omsetning overstiger 50 000 kr (eks. mva) innenfor en rullerende 12-månedersperiode (140 000 kr for veldedige og allmennyttige organisasjoner). Grensen gjelder ikke kalenderår alene, men løpende 12 måneder.':
    'VAT liability starts the moment taxable turnover exceeds NOK 50,000 (excl. VAT) within any rolling 12-month window (NOK 140,000 for charitable and non-profit organisations). The limit is rolling over 12 months, not reset on 1 January.',
  'Når du utsteder fakturaen som passerer 50 000 kr, skal denne fakturaen egentlig ha mva. Fordi registreringen tar litt tid, sender du først faktura uten mva med merknad om etterfakturering, og sender en egen mva-faktura straks registreringen er godkjent.':
    'The invoice that crosses NOK 50,000 is subject to VAT. Since registration takes time, issue that invoice without VAT noting that VAT will be billed once registered, then send a separate VAT-only invoice as soon as approval arrives.',
  'Myntos overvåker rullerende 12-måneders avgiftspliktig omsetning, varsler når du nærmer deg 50 000 kr og har egen veileder for mva-registrering, tilbakegående avgiftsoppgjør og etterfakturering til 0 kr.':
    'Myntos monitors rolling 12-month taxable turnover, alerts you as you approach NOK 50,000, and includes a dedicated guide for VAT registration, retroactive VAT claims, and VAT re-invoicing at NOK 0.',

  'Utgående mva skal beregnes på alt avgiftspliktig salg av varer og tjenester i Norge og spesifiseres med sats og beløp på salgsdokumentet etter bokføringsforskriften § 5-1-1.':
    'Output VAT must be charged on all taxable sales of goods and services in Norway and shown with rate and amount on the sales document under Bookkeeping Regulations § 5-1-1.',
  'Husk at utgående mva aldri er en del av bedriftens resultat: når du priser tjenestene dine eller regner på marginer, skal du alltid regne på beløpet eks. mva.':
    'Remember that output VAT is never part of your company profit: when pricing services or calculating margins, always work from amounts excluding VAT.',
  'Når selskapet er mva-registrert, beregner Myntos utgående mva per fakturalinje, kontrollerer salgsdokumentet mot § 5-1 og fører beløpet rett på 2700-serien og mva-meldingen til 0 kr.':
    'Once VAT-registered, Myntos calculates output VAT per invoice line, validates sales documents against § 5-1, and posts straight to the 2700 accounts and VAT return at NOK 0.',

  'Mva-registrerte virksomheter har fradrag for inngående mva på anskaffelser til bruk i den avgiftspliktige virksomheten (merverdiavgiftsloven § 8-1). Kjøp til privat bruk, representasjon, servering og personbiler gir ikke mva-fradrag.':
    'VAT-registered businesses may deduct input VAT on purchases for use in their taxable activity (VAT Act § 8-1). Private purchases, client entertainment, catering, and passenger cars do not qualify for VAT deduction.',
  'Utenlandske kvitteringer (for eksempel fra amerikanske SaaS-leverandører) har ikke norsk inngående mva å trekke fra direkte; slike tjenestekjøp føres i stedet med omvendt avgiftsplikt (kode 86).':
    'Foreign invoices (for example from US SaaS providers) contain no Norwegian input VAT to deduct directly; instead, remote services from abroad are posted with reverse-charge VAT (code 86).',
  'Når du laster opp en kvittering eller mottar EHF, foreslår Myntos riktig mva-kode og skiller automatisk mellom fradragsberettigede kostnader og kostnader uten mva-fradrag til 0 kr.':
    'When you upload a receipt or receive an EHF invoice, Myntos suggests the right VAT code and automatically separates deductible expenses from non-deductible items at NOK 0.',

  'Ved kjøp av fjernleverbare tjenester fra utlandet (programvare, annonsering, skytjenester) skal norske næringsdrivende beregne norsk mva selv (kode 86). Ved vareimport fra utlandet beregnes innførselsmva i mva-meldingen på grunnlag av tolldeklarasjonen (kode 81/83).':
    'When buying remote services from abroad (software, advertising, cloud hosting), Norwegian businesses self-assess Norwegian VAT (code 86). For imported physical goods, import VAT is reported on the VAT return from the customs declaration (code 81/83).',
  'Selv virksomheter som ikke er mva-registrerte kan bli pliktige til å levere egen mva-melding for kjøp av fjernleverbare tjenester fra utlandet dersom kjøpene overstiger 2 000 kr i et kvartal.':
    'Even businesses that are not VAT-registered may have to file a reverse-charge VAT return if purchases of remote services from abroad exceed NOK 2,000 in a quarter.',
  'Myntos gjenkjenner utenlandske leverandørfakturaer i bilagsleseren, foreslår mva-kode 86/81/83 og fører både beregnet utgående og fradragsberettiget inngående mva på riktige poster i mva-meldingen til 0 kr.':
    'Myntos recognises foreign supplier invoices in its document reader, proposes VAT code 86/81/83, and posts both calculated output and deductible input VAT to the right VAT-return lines at NOK 0.',

  'Ordinære mva-registrerte foretak leverer mva-melding annenhver måned med frist den 10. i påfølgende måned (for termin 3 er fristen 31. august). Virksomheter med under 1 million kr i årlig omsetning kan søke om årstermin (frist 10. mars), og primærnæring leverer årlig (frist 10. april).':
    'Standard VAT-registered businesses file every two months by the 10th of the following month (term 3 is due 31 August). Businesses with annual turnover under NOK 1 million may apply for annual filing (due 10 March), and primary-sector farms file annually (due 10 April).',
  'Lever alltid mva-melding selv om du har hatt 0 kr i omsetning og kjøp i terminen (nullmelding). Manglende levering utløser tvangsmulkt fra Skatteetaten fra første dag etter fristen.':
    'Always submit a VAT return even when turnover and purchases are NOK 0 for the period (nil return). Late filing triggers daily coercive fines from Skatteetaten starting the day after the deadline.',
  'Myntos bygger mva-meldingen automatisk fra hovedboken, kjører Skatteetatens egen valideringskontroll før innsending og leverer meldingen via ID-porten eller Altinn til 0 kr.':
    'Myntos builds the VAT return automatically from the general ledger, runs Skatteetaten’s validation check before filing, and submits via ID-porten or Altinn at NOK 0.',

  'Norsk Standard 4102 deler regnskapskontoene i balansekontoer (klasse 1–2), inntektskontoer (klasse 3), kostnadskontoer for varekostnad, lønn og drift (klasse 4–7) og finans- og skattekontoer (klasse 8). Kontoplanen er koblet direkte til Skatteetatens standardkontoer og næringsspesifikasjon.':
    'Norwegian Standard 4102 organises accounts into balance-sheet accounts (classes 1–2), revenue accounts (class 3), expense accounts for cost of goods, payroll, and operating expenses (classes 4–7), and finance and tax accounts (class 8). The chart links directly to Skatteetaten’s standard accounts and business tax specification.',
  'Les guiden om VOEC og import-mva': 'Read the guide to VOEC and import VAT',
  'Se hvordan årsoppgjør for AS fungerer i Myntos': 'See how year-end filing for AS works in Myntos',
  'Ikke opprett unødvendig mange egne kontoer: jo nærmere du holder deg standard kontoplan, desto enklere blir det å sammenligne tall mellom år, levere skattemelding og samarbeide med regnskapsfører.':
    'Avoid creating unnecessary custom accounts: staying close to the standard chart makes year-over-year comparisons, tax returns, and collaboration with an accountant far simpler.',
  'Myntos setter opp komplett NS 4102-kontoplan med ferdig SAF-T- og næringsspesifikasjonskobling ut fra organisasjonsnummeret ditt, pluss gratis AI- og fritekstsøk i Kontohjelp.':
    'Myntos sets up a complete NS 4102 chart with ready SAF-T and tax-specification mappings from your organisation number, plus free AI and full-text lookup in Account Help.',

  'Bokføringsloven § 5 krever kunde- og leverandørspesifikasjon (reskontro) som viser alle transaksjoner og utestående saldo per kunde og leverandør. Summen av alle kundereskontroer må alltid stemme med konto 1500, og leverandørreskontroene med konto 2400.':
    'Section 5 of the Bookkeeping Act requires customer and supplier subledgers showing all transactions and open balances per party. Total customer subledgers must always reconcile with account 1500, and supplier subledgers with account 2400.',
  'Gå gjennom aldersfordelt reskontro en gang i måneden: da fanger du opp ubetalte kundefakturaer tidlig og oppdager hvis en innbetaling ble ført direkte mot salgsinntekt i stedet for mot fakturaen.':
    'Review aged receivables and payables once a month: you catch overdue customer invoices early and spot any payment accidentally booked straight to sales instead of clearing the invoice.',
  'Myntos vedlikeholder kunde- og leverandørreskontro automatisk ved hver faktura, kreditnota og betaling, og gir aldersfordelt rapport (30/60/90 dager) i PDF og CSV til 0 kr.':
    'Myntos maintains customer and supplier subledgers automatically on every invoice, credit note, and payment, offering 30/60/90-day aged reports in PDF and CSV at NOK 0.',

  'Alle utstedte kredittfakturaer skal føres mot kundefordringer (konto 1500) på fakturadato, slik at inntekten og utgående mva bokføres i riktig periode selv om kunden betaler senere.':
    'Every issued credit invoice must post to accounts receivable (account 1500) on the invoice date so revenue and output VAT land in the right period even when paid later.',
  'Bruker du KID på fakturaen, matches innbetalingene automatisk mot riktig kundefordring uten at du må lete etter ufullstendige betalingsmeldinger i nettbanken.':
    'Using a KID payment reference on invoices matches incoming bank payments automatically to the right receivable without chasing incomplete payment notes.',
  'I Myntos oppdateres 1500 Kundefordringer automatisk fra Faktura, med gratis KID, 0 kr Peppol EHF, purring og automatisk matching ved bankavstemming.':
    'In Myntos, account 1500 Accounts Receivable updates automatically from Invoices, with free KID, NOK 0 Peppol EHF, reminders, and automatic matching during bank reconciliation.',

  'Mottatte leverandørfakturaer som betales etter fakturadato skal bokføres på konto 2400 Leverandørgjeld med tilknyttet leverandørreskontro, slik at kostnad og inngående mva kommer i riktig termin.':
    'Incoming supplier invoices paid after the invoice date must be posted to account 2400 Accounts Payable with a linked supplier subledger so expenses and input VAT fall in the right term.',
  'Bokfør alltid hele leverandørfakturaen når den mottas, ikke først når den betales. Det gir deg full oversikt over forfall i likviditetsprognosen og riktig mva-termin.':
    'Always book the supplier invoice upon receipt rather than waiting until payment. That keeps upcoming due dates visible in your cash-flow forecast and ensures the right VAT period.',
  'Leverandørfakturaer som kommer inn som EHF eller e-post til din @myntos.no-adresse havner i Innboks, leses av KI og føres mot leverandørreskontro (2400) med attestering og betalingsfil til 0 kr.':
    'Supplier invoices arriving via EHF or your company @myntos.no inbox land in Received, are read by AI, and post to supplier payables (2400) with approvals and payment batches at NOK 0.',

  'Bokføringsforskriften § 5-2-7 forbyr endring eller sletting av utstedte salgsdokumenter. Dersom en faktura har feil beløp, feil kjøper eller skal annulleres, må du utstede en kreditnota som henviser til opprinnelig fakturanummer.':
    'Bookkeeping Regulations § 5-2-7 prohibits editing or deleting issued sales documents. If an invoice has the wrong amount, wrong buyer, or must be cancelled, you must issue a credit note referencing the original invoice number.',
  'Utsted alltid kreditnotaen på dagens dato eller i gjeldende mva-termin, aldri bakdatert inn i en allerede innlevert og låst mva-periode.':
    'Always issue credit notes on today’s date or inside the active VAT term, never backdated into an already filed and locked VAT period.',
  'Fra enhver utstedt faktura i Myntos kan du opprette full eller delvis kreditnota med ett klikk, med automatisk referanse til originalfakturaen og utsendelse via Peppol EHF eller e-post til 0 kr.':
    'From any issued invoice in Myntos you can issue a full or partial credit note in one click, with automatic reference to the original invoice and delivery via Peppol EHF or email at NOK 0.',

  'Fra 1. januar 2027 strammes bokføringsreglene i Norge inn slik at bokføringspliktige bedrifter må kunne sende strukturert e-faktura (EHF / Peppol BIS Billing 3.0) ved salg til andre bedrifter registrert i ELMA. Offentlige virksomheter har allerede hatt mottakskrav for EHF i mange år.':
    'From 1 January 2027, Norwegian bookkeeping rules tighten so bookkeeping-obligated businesses must be able to send structured e-invoices (EHF / Peppol BIS Billing 3.0) when selling to businesses registered in ELMA. Public bodies have required EHF for years.',
  'Slå på både sending og mottak av EHF i god tid før 2027. Når leverandørene sender deg EHF i stedet for PDF på e-post, får du riktige beløp, KID, forfallsdato og mva rett inn i regnskapet uten feiltasting.':
    'Turn on both sending and receiving EHF well before 2027. When suppliers send EHF instead of PDFs by email, exact amounts, KID, due dates, and VAT arrive straight in your books with zero manual entry.',
  'I Myntos er både sending og mottak av Peppol EHF 100 % gratis uten stykkpris og uten EHF-grense. Aktivering i ELMA skjer rett fra Innstillinger for selskapet.':
    'In Myntos both sending and receiving Peppol EHF are 100% free with no per-invoice fee and no EHF cap. ELMA activation takes place right inside Company settings.',

  'Etter regnskapsloven § 4-1 skal inntekter resultatføres når de er opptjent, og kostnader i samme periode som tilhørende inntekt (sammenstillingsprinsippet). Forhåndsbetalte kostnader som gjelder neste år føres som forskuddsbetalt kostnad i balansen (1700).':
    'Under Accounting Act § 4-1, revenues are recognised when earned and costs in the same period as the related revenue (the matching principle). Prepaid expenses belonging to next year sit on the balance sheet as prepaid expenses (1700).',
  'For små bedrifter gjelder vesentlighetsprinsippet: små beløp som løper jevnt hvert år trenger sjelden å periodiseres, men større årsforsikringer, årslisenser og forskuddsfakturert husleie bør periodiseres ved årsslutt.':
    'Small businesses may apply materiality: minor recurring costs rarely need deferral, whereas larger annual insurance policies, annual software licences, and prepaid rent should be accrued at year-end.',
  'Under Periodisering i Myntos velger du startmåned og antall måneder, så foreslår og bokfører Myntos de månedlige periodiseringsbilagene automatisk til 0 kr.':
    'Under Accruals in Myntos you pick the start month and number of months, and Myntos proposes and posts the monthly deferral vouchers automatically at NOK 0.',

  'Skatteloven § 14-40 krever at varige og betydelige driftsmidler med kostpris på 30 000 kr eller mer (eks. mva for mva-pliktige) og forventet brukstid på minst tre år skal aktiveres i balansen og avskrives over tid.':
    'Tax Act § 14-40 requires lasting, significant business assets costing NOK 30,000 or more (excl. VAT if VAT-registered) with an expected useful life of at least three years to be capitalised on the balance sheet and depreciated.',
  'Grensen på 30 000 kr gjelder per enkeltstående driftsmiddel eller samlet enhet som bare fungerer sammen (for eksempel skjerm, PC og dokkingstasjon kjøpt samlet).':
    'The NOK 30,000 threshold applies per standalone asset or combined unit that only functions together (such as a workstation, monitor, and dock bought together).',
  'Registrerer du et driftsmiddel i anleggsregisteret i Myntos, aktiveres det på riktig balansekonto i klasse 12 og inngår automatisk i beregningen av årets avskrivninger til 0 kr.':
    'When you register an asset in Myntos’s fixed-asset register, it capitalises to the right class-12 balance account and feeds automatically into annual depreciation at NOK 0.',

  'Skattemessig saldoavskrivning følger faste saldogrupper i skatteloven § 14-43 (blant annet gruppe a kontormaskiner 30 %, gruppe c vogntog/varebiler 24 % og gruppe d maskiner/inventar/personbiler 20 %). Avskrivningen beregnes av gjenstående saldo ved årets slutt.':
    'Norwegian tax depreciation follows fixed declining-balance pools in Tax Act § 14-43 (including group a office equipment 30%, group c vans/trucks 24%, and group d machinery/fixtures/cars 20%), applied to the closing balance each year.',
  'Sjekk at du skiller mellom anskaffelser over 30 000 kr (som aktiveres og avskrives) og vedlikehold eller småutstyr under 30 000 kr (som normalt kostnadsføres direkte).':
    'Be sure to separate capital additions above NOK 30,000 (capitalised and depreciated) from repairs or small tools under NOK 30,000 (normally expensed immediately).',
  'Anleggsregisteret i Myntos utleder saldoen direkte fra hovedboken per år, beregner avskrivninger etter riktige saldosatser og posterer avskrivningsbilaget rett i regnskapet til 0 kr.':
    'Myntos’s fixed-asset register derives the pool balance straight from the general ledger each year, computes depreciation using statutory rates, and posts the depreciation voucher at NOK 0.',

  'Utgående balanse per 31. desember ett år skal alltid være lik inngående balanse per 1. januar neste år (kontinuitetsprinsippet i regnskapsloven). Resultatkontoer (klasse 3–8) starter alltid på 0 ved nytt regnskapsår.':
    'Closing balances on 31 December must always equal opening balances on 1 January the next year (continuity principle). Income and expense accounts (classes 3–8) always reset to zero at the start of a new financial year.',
  'Flytter du til nytt regnskapsprogram midt i året eller ved årsskiftet, er SAF-T-eksport fra det gamle programmet mye sikrere enn å taste inn inngående balanse for hånd.':
    'When moving to new accounting software mid-year or at year-end, importing a SAF-T export from the old program is far safer than keying in opening balances by hand.',
  'Myntos leser inn inngående balanse automatisk fra SAF-T-filer fra Fiken, Tripletex, PowerOffice Go, Conta eller andre programmer, eller lar deg legge inn balansen manuelt med sanntidskontroll til 0 kr.':
    'Myntos imports opening balances automatically from SAF-T files exported from Fiken, Tripletex, PowerOffice Go, Conta, or other programs, or lets you enter them manually with live balance checks at NOK 0.',

  'Alle regnskapspliktige og bokføringspliktige virksomheter må avslutte regnskapsåret med avstemte balansekontoer, beregnet skattekostnad (22 % selskapsskatt for AS) og disponering av årsresultat mot egenkapital eller avsatt utbytte.':
    'Every Norwegian business must close the financial year with reconciled balance-sheet accounts, calculated tax expense (22% corporate tax for AS), and allocation of net profit to retained earnings or dividends.',
  'Avstem bankkonto 1920, kundefordringer, leverandørgjeld, mva og lønn (A07) før du lukker året. Jo renere avstemming før lukking, desto raskere går både skattemelding og årsregnskap.':
    'Reconcile bank account 1920, receivables, payables, VAT, and payroll (A07) before closing the year. Cleaner reconciliations make both tax returns and annual accounts much faster.',
  'Årsavslutningen i Myntos leder deg gjennom kontrollpunkter, beregner selskapsskatt og utbytteavsetning, bokfører lukkebilaget og låser året klart for skattemelding og RR-0002 til 0 kr.':
    'Year-end closing in Myntos walks you through checks, computes corporate tax and dividend allocations, posts the closing voucher, and locks the year ready for tax returns and RR-0002 at NOK 0.',

  'Fristen for skattemelding med næringsspesifikasjon er 31. mai for både aksjeselskaper (AS) og enkeltpersonforetak (ENK / enkeltmannsforetak). Aksjeselskaper må levere direkte fra et godkjent regnskaps- eller årsoppgjørssystem.':
    'The deadline for the tax return with business specification is 31 May for both limited companies (AS) and sole proprietorships (ENK). Limited companies must file directly from an approved accounting or year-end system.',
  'For et ENK overføres næringsdelen med beregnet personinntekt til din personlige skattemelding på skatteetaten.no, hvor du kontrollerer de private postene før endelig innsending.':
    'For an ENK, the business section with calculated personal business income transfers to your personal tax return at skatteetaten.no, where you review private items before final submission.',
  'Myntos bygger hele næringsspesifikasjonen og skattemeldingen for både AS og ENK fra det avsluttede regnskapsåret, kjører Skatteetatens validering og sender inn via Altinn til 0 kr.':
    'Myntos builds the complete business specification and tax return for both AS and ENK from the closed year, runs Skatteetaten validation, and files via Altinn at NOK 0.',

  'Alle norske aksjeselskaper har regnskapsplikt etter regnskapsloven og må sende inn årsregnskap (RR-0002) med resultatregnskap, balanse og noter til Regnskapsregisteret innen 31. juli. Forsinket levering gir ukentlig forsinkelsesgebyr.':
    'Every Norwegian AS has a statutory duty to file annual accounts (RR-0002) containing profit and loss, balance sheet, and notes to the Register of Company Accounts by 31 July. Late filing incurs weekly penalties.',
  'Styret må fastsette årsregnskapet og generalforsamlingen må godkjenne det innen 30. juni (seks måneder etter regnskapsårets slutt), før innsendingsfristen 31. juli.':
    'The board must sign off and the general meeting must approve the annual accounts by 30 June (six months after year-end), ahead of the 31 July filing deadline.',
  'Myntos genererer komplett årsregnskap (RR-0002) med obligatoriske noter for små foretak, styre- og generalforsamlingsprotokoll og sender det rett til Regnskapsregisteret over Altinn 3 til 0 kr.':
    'Myntos generates complete annual accounts (RR-0002) with mandatory small-company notes plus board and AGM minutes, and files directly to Regnskapsregisteret over Altinn 3 at NOK 0.',

  'Alle norske aksjeselskaper (også inaktive selskaper og holdingselskaper) må levere aksjonærregisteroppgaven (RF-1086) til Skatteetaten innen 31. januar hvert år. Fra juni 2026 leveres oppgaven fra et sluttbrukersystem over Altinn 3.':
    'Every Norwegian AS (including dormant and holding companies) must file the shareholder register return (RF-1086) to Skatteetaten by 31 January each year. From June 2026 it is filed from an accounting system over Altinn 3.',
  'Selv om det ikke har vært endringer i eierskap eller utbytte i løpet av året, er RF-1086 obligatorisk. Tallene danner grunnlaget for aksjonærenes forhåndsutfylte skattemelding.':
    'Even with zero ownership changes or dividends during the year, RF-1086 is mandatory. Its figures populate each shareholder’s prefilled personal tax return.',
  'Myntos har innebygd aksjeeierbok (aksjeloven § 4-5) som bygger RF-1086 automatisk og sender den direkte til Skatteetaten via Altinn 3 systembruker til 0 kr.':
    'Myntos includes a built-in shareholder register (Companies Act § 4-5) that generates RF-1086 automatically and submits it directly to Skatteetaten via Altinn 3 system user at NOK 0.',

  'Bokføringspliktige med over 5 millioner kr i omsetning (eller som har bokførte opplysninger elektronisk tilgjengelig) må kunne gjengi regnskapet i SAF-T Financial XML-format på forespørsel fra Skatteetaten. Formatet brukes også som universell flyttefil mellom norske regnskapsprogrammer.':
    'Businesses with turnover above NOK 5 million (or holding electronic accounting records) must be able to export SAF-T Financial XML on request from Skatteetaten. The format also serves as the universal portability file between Norwegian accounting systems.',
  'Velg aldri et regnskapsprogram som tar betalt for SAF-T-eksport eller låser uthenting bak et dyrt abonnement. Dine egne regnskapstall skal alltid kunne tas ut gratis.':
    'Never pick an accounting program that charges for SAF-T exports or locks your books behind an expensive plan. Your own accounting data should always be free to export.',
  'Myntos støtter både import og eksport av validert SAF-T Financial v1.30 og v1.40 (pluss komplett ZIP-arkiv med bilagsfiler) ubegrenset til 0 kr for alltid.':
    'Myntos supports unlimited import and export of validated SAF-T Financial v1.30 and v1.40 (plus complete ZIP receipt archives) at NOK 0 forever.',

  'Bokføringsforskriften § 6-1 krever dokumentert avstemming av bankkontoer ved hver rapporteringstermin og ved årsavslutning, slik at regnskapets saldo på 1920 stemmer eksakt med kontoutskriften fra banken.':
    'Bookkeeping Regulations § 6-1 requires documented reconciliation of bank accounts at every reporting term and at year-end so ledger account 1920 matches the bank statement to the øre.',
  'For små bedrifter med moderat antall transaksjoner tar filbasert bankavstemming med camt.053 et minutt i måneden og sparer deg for bankens egne API-gebyrer. Har du høyt volum, gir direkte PSD2-bankkobling automatisk daglig synk.':
    'For small businesses with moderate transaction volume, file-based camt.053 reconciliation takes a minute per month and avoids bank API fees. At higher volume, live PSD2 bank sync automates daily updates.',
  'Filbasert bankavstemming (camt.053, OCR/camt.054 og pain.001) er 0 kr for alltid i Myntos. Ønsker du sanntidssaldo, automatisk synk og BankID-betalinger mot 90 norske banker, er PSD2 inkludert i valgfrie planer fra 49 kr/mnd eks. mva.':
    'File-based bank reconciliation (camt.053, OCR/camt.054, and pain.001) is NOK 0 forever in Myntos. If you want live balances, scheduled sync, and BankID payments across 90 Norwegian banks, PSD2 is included in optional plans from NOK 49/mo excl. VAT.',

  'Arbeidsgivere skal levere a-melding (A02) hver måned det er utbetalt lønn eller finnes aktive arbeidsforhold, senest den 5. i påfølgende måned. Tilbakemeldingen (A03) inneholder KID og kontonummer for innbetaling av forskuddstrekk og arbeidsgiveravgift.':
    'Employers must file an A-melding (A02) every month wages are paid or active employments exist, by the 5th of the following month. The feedback (A03) supplies KID and account details for paying withholding tax and employer NIC.',
  'Bruk alltid A07-avstemmingsinformasjon ved slutten av året for å kontrollere at summen av innrapportert lønn, skattetrekk og arbeidsgiveravgift i Altinn stemmer krone for krone med hovedboken.':
    'Always run A07 year-end reconciliation to confirm that total reported wages, withholding tax, and employer NIC in Altinn match your general ledger down to the last krone.',
  'Myntos kjører full lønn etter 2026-regler, henter elektroniske skattekort, sender A02 til Altinn, leser A03-tilbakemelding og avstemmer A07 til 0 kr uten pris per ansatt.':
    'Myntos runs full payroll under 2026 rules, fetches electronic tax cards, files A02 to Altinn, reads A03 feedback, and reconciles A07 at NOK 0 with no per-employee fee.',

  'Arbeidsgiveravgift (AGA) beregnes på bruttolønn, feriepenger, skattepliktige naturalytelser og arbeidsgivers pensjonsinnskudd (OTP). Satsen styres av virksomhetens sone (14,1 % i sone 1, ned til 0 % i sone 5) og betales annenhver måned (15. januar, mars, mai, juli, september og november).':
    'Employer National Insurance Contributions (AGA) apply to gross salary, holiday pay, taxable benefits in kind, and employer pension contributions (OTP). Rates depend on geographic zone (14.1% in Zone 1 down to 0% in Zone 5) and are paid bi-monthly on the 15th.',
  'Husk at arbeidsgiveravgift også påløper på feriepenger når de utbetales og på arbeidsgivers tilskudd til OTP. Det gjør at reell lønnskostnad typisk er 26–30 % høyere enn avtalt bruttolønn i sone 1.':
    'Remember that employer NIC also applies to holiday pay upon payout and to employer OTP contributions, making true payroll cost typically 26–30% above base gross salary in Zone 1.',
  'Myntos slår opp riktig AGA-sone automatisk, beregner avgiften på lønn, feriepenger og OTP og rapporterer alt i a-meldingen til 0 kr.':
    'Myntos looks up the right AGA zone automatically, computes contributions on wages, holiday pay, and OTP, and reports everything in the A-melding at NOK 0.',

  'Fra 1. januar 2026 er kravet om egen skattetrekkskonto (konto 1950) avskaffet i Norge. Arbeidsgiver skal i stedet betale trukket skatt direkte til Skatteetaten senest første virkedag etter selve lønnsutbetalingen.':
    'From 1 January 2026, the separate tax-withholding bank account (account 1950) was abolished in Norway. Employers instead pay withheld tax directly to Skatteetaten no later than the first business day after payday.',
  'Hent alltid oppdatert elektronisk skattekort før første lønnskjøring hvert år og når en ny ansatt starter. Uten gyldig skattekort må arbeidsgiver trekke 50 % skatt.':
    'Always fetch fresh electronic tax cards before the first payroll run each year and whenever a new employee starts. Without a valid tax card, the employer must withhold 50% tax.',
  'Myntos følger 2026-reglene for direkte innbetaling av forskuddstrekk (uten konto 1950), henter skattekort fra Skatteetaten og gir ferdig betalingsinformasjon fra A03 til 0 kr.':
    'Myntos follows the 2026 direct-payment withholding rules (no account 1950), fetches tax cards from Skatteetaten, and displays payment details from A03 at NOK 0.',

  'Ferieloven gir arbeidstakere rett på minst 10,2 % feriepenger av feriepengegrunnlaget (12 % ved tariffestet eller avtalt fem ukers ferie, pluss 2,3 % tillegg for ansatte over 60 år). Feriepenger opptjenes året før de utbetales.':
    'The Holiday Act entitles employees to at least 10.2% holiday pay on qualifying earnings (12% for five weeks’ holiday, plus 2.3% extra for employees over 60). Holiday pay is earned the year before it is paid out.',
  'Feriepenger kostnadsføres i opptjeningsåret (sammen med påløpt arbeidsgiveravgift på 2780), selv om de først betales ut neste sommer. Da viser resultatregnskapet riktig lønnskostnad i riktig år.':
    'Holiday pay is expensed in the year earned (together with accrued employer NIC on 2780), even though it is paid out the following summer, keeping annual payroll costs accurate.',
  'Ved hver lønnskjøring i Myntos avsettes feriepenger (5020/2940) og påløpt AGA (5400/2780) automatisk, og utbetalingen neste år håndteres i egen feriepengekjøring til 0 kr.':
    'On every payroll run in Myntos, holiday pay (5020/2940) and accrued AGA (5400/2780) accrue automatically, and next year’s payout runs through the dedicated holiday-pay flow at NOK 0.',

  'Lov om obligatorisk tjenestepensjon (OTP) krever pensjonssparing på minst 2 % av lønn fra første krone når foretaket oppfyller kravene til antall ansatte og stillingsbrøk (for eksempel minst to personer som begge har 75 % stilling, eller minst en ansatt uten eierinteresse med 75 % stilling).':
    'Norway’s Mandatory Occupational Pension Act (OTP) requires pension savings of at least 2% of salary from the first krone once staffing thresholds are met (such as two people at 75% FTE or one non-owner employee at 75% FTE).',
  'Husk at arbeidsgiveravgift beregnes av arbeidsgivers OTP-innskudd på samme måte som på vanlig lønn, og at OTP-avtale må inngås hos godkjent pensjonsleverandør innen seks måneder etter at plikten inntrer.':
    'Remember that employer NIC applies to employer OTP contributions just like salary, and an OTP agreement with an approved pension provider must be signed within six months of triggering the requirement.',
  'I lønnsmodulen i Myntos legger du inn selskapets OTP-sats per ansatt, så beregnes og bokføres pensjonskostnad og tilhørende arbeidsgiveravgift automatisk ved hver lønnskjøring til 0 kr.':
    'In Myntos’s payroll module you enter the OTP rate per employee, and pension expense plus employer NIC are calculated and posted automatically on every payroll run at NOK 0.',

  'Etter skatteloven § 6-21 og tilhørende forskrift er kostnader til representasjon som hovedregel ikke fradragsberettiget skattemessig, og etter merverdiavgiftsloven § 8-3 gis det aldri fradrag for inngående mva på servering og representasjon.':
    'Under Tax Act § 6-21 and regulations, client entertainment is generally non-deductible for income tax, and under VAT Act § 8-3 input VAT on catering and entertainment is never deductible.',
  'Skriv alltid navn på deltakere, selskap og forretningsmessig formål direkte på kvitteringen (eller i bilagsnotatet). Unntaket for beskjeden bevertning av kunder uten brennevin har strenge beløps- og dokumentasjonskrav.':
    'Always record attendee names, company, and business purpose on the receipt or voucher note. The narrow exception for modest client meals without spirits has strict per-person caps and documentation rules.',
  'Når du registrerer kundemiddag eller representasjon i Myntos, foreslås riktig konto (7350/7360) med mva-kode 0 automatisk og permanent skatteforskjell håndteres i skattemeldingen til 0 kr.':
    'When you record a client dinner or entertainment in Myntos, the right account (7350/7360) with VAT code 0 is suggested automatically and the permanent tax difference flows into the tax return at NOK 0.',

  'Bokføringsloven krever at bokførte opplysninger sikres mot utilsiktet eller uautorisert endring etter rapportering. Ved å låse ferdig avstemte perioder hindrer du at nye bilag forandrer tall som allerede er levert i mva-melding eller a-melding.':
    'The Bookkeeping Act requires posted records to be protected against accidental or unauthorised changes after reporting. Locking reconciled periods prevents new vouchers from altering figures already filed in VAT returns or A-meldinger.',
  'Gjør det til en fast vane å låse perioden rett etter at mva-meldingen er sendt og banken er avstemt. Skulle du oppdage en feil senere, føres rettelsen som et nytt bilag i åpen periode.':
    'Make it a habit to lock each period right after filing the VAT return and reconciling the bank. If you find an error later, post a correcting voucher in an open period.',
  'I Myntos kan eier og administrator låse avstemte måneder under Perioder, med full hendelseslogg og krav om skriftlig begrunnelse dersom en låst periode unntaksvis må åpnes igjen, til 0 kr.':
    'In Myntos, owners and admins can lock reconciled months under Periods with a full audit log and a mandatory written reason if a locked period ever needs reopening, at NOK 0.',

  'Aksjeloven § 3-4 pålegger styret i et AS å påse at selskapet til enhver tid har forsvarlig likviditet, altså evne til å dekke løpende forpliktelser etter hvert som de forfaller.':
    'Limited Liability Companies Act § 3-4 requires the board of an AS to ensure sound liquidity at all times, meaning the ability to meet ongoing obligations as they fall due.',
  'Følg spesielt med på store faste forfall som annenhver måneds mva, forskuddstrekk, arbeidsgiveravgift og forskuddsskatt. En 90-dagers likviditetsprognose avslører trange måneder lenge før kontoen blir tom.':
    'Watch lumpy statutory due dates closely, especially bi-monthly VAT, withholding tax, employer NIC, and advance tax. A 90-day cash-flow forecast flags tight months well before the bank account runs dry.',
  'Myntos har innebygd 30 til 180 dagers likviditetsprognose som kombinerer banksaldo, forfalte kundefordringer, ubetalte leverandørfakturaer, lønn og skattefrister i en samlet oversikt til 0 kr.':
    'Myntos includes a built-in 30-to-180-day cash-flow forecast combining bank balances, open customer invoices, unpaid supplier bills, payroll, and tax deadlines in one view at NOK 0.',
};

const bundle: TranslationBundle = {
  exact: EXACT,
};

export default bundle;
