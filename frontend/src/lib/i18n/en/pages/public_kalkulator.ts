/**
 * English translation bundle for `/kalkulator/*` (public Norwegian accounting calculators).
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { KR_AMOUNT_PATTERN } from './public_helpers';
import { PUBLIC_SHARED_EXACT } from "./public_shared";

function formatEnKr(amount: string): string {
  const [whole = '', dec] = amount.trim().split(',');
  const enWhole = whole.replace(/[\s\u00a0]+/g, ',');
  return dec !== undefined ? `NOK ${enWhole}.${dec}` : `NOK ${enWhole}`;
}

const EXACT: Record<string, string> = {
  ...PUBLIC_SHARED_EXACT,
  // ===========================================================================
  // /kalkulator/*: Free Norwegian accounting calculators (2026–2027)
  // ===========================================================================
  Kalkulatorer: 'Calculators',
  'Inntektsår (satser)': 'Tax year (rates)',
  '2027-satser': '2027 rates',
  '2026-satser': '2026 rates',
  'Gratis regnskapskalkulatorer (2026–2027): mva, lønn og skatt | Myntos':
    'Free Norwegian accounting calculators (2026–2027): VAT, payroll, and tax | Myntos',
  'Oppdatert med 2026- og 2027-satser (23. desember 2026)':
    'Updated with 2026 and 2027 rates (23 December 2026)',
  'Gratis regnskapskalkulatorer for norske bedrifter':
    'Free accounting calculators for Norwegian businesses',
  'Beregn mva, arbeidsgiveravgift, kjøregodtgjørelse, lønn mot utbytte, ENK eller AS og timepris rett i nettleseren. Alle kalkulatorene støtter norske 2026- og 2027-satser, krever ingen innlogging og sender ingen tall til noen server.':
    'Calculate VAT, employer’s national insurance (AGA), mileage allowance, salary vs. dividend, ENK vs. AS, and hourly rate right in your browser. Every calculator supports official Norwegian 2026 and 2027 rates, requires no login, and sends no numbers to any server.',
  'Åpne kalkulator →': 'Open calculator →',
  'Mer for norske AS og ENK': 'More for Norwegian AS and ENK companies',
  'Trenger du selve regnskapsprogrammet bak tallene? Hele kjerneregnskapet i Myntos er gratis (0 kr for alltid) for både AS, ENK og holdingselskaper.':
    'Need the accounting software behind the numbers? Myntos’s full core accounting program is free (NOK 0 forever) for AS, ENK, and holding companies.',
  'Regnskapsprogram for AS': 'Accounting software for AS',
  'Regnskapsprogram for ENK': 'Accounting software for ENK',
  'Kontohjelp (NS 4102)': 'Account helper (NS 4102)',
  'MVA-kalkulator': 'VAT calculator',
  'MVA-kalkulator (25 %, 15 %, 12 %)': 'VAT calculator (25%, 15%, 12%)',
  'MVA-kalkulator (25 %, 15 %, 12 %): regn ut mva | Myntos':
    'Norwegian VAT calculator (25%, 15%, 12%): calculate VAT | Myntos',
  'Regn raskt ut merverdiavgift begge veier med norske 2026- og 2027-satser: 25 % alminnelig sats, 15 % næringsmidler og 12 % persontransport, overnatting og kultur.':
    'Quickly calculate Norwegian VAT both ways with 2026 and 2027 rates: 25% standard rate, 15% food and drink, and 12% passenger transport, accommodation, and culture.',
  'Legg til eller trekk ut norsk mva (25 %, 15 % eller 12 %) på et sekund.':
    'Add or extract Norwegian VAT (25%, 15%, or 12%) in a second.',
  'MVA · 2026–2027-satser': 'VAT · 2026–2027 rates',
  'Les om mva-melding til 0 kr i Myntos →': 'Read about NOK 0 VAT returns in Myntos →',
  'Hvordan trekker jeg ut 25 % mva fra en pris inkl. mva?':
    'How do I extract 25% VAT from a VAT-inclusive price?',
  'Del beløpet inkl. mva på 1,25 for å finne prisen eks. mva (eller gang med 0,8). Differansen mellom beløpet inkl. mva og beløpet eks. mva er merverdiavgiften (tilsvarende 20 % av totalbeløpet inkl. mva).':
    'Divide the VAT-inclusive amount by 1.25 to find the net price (or multiply by 0.8). The difference between the gross and net amount is the VAT (20% of the gross total).',
  'Hvilke mva-satser gjelder i Norge i 2026 og 2027?': 'Which VAT rates apply in Norway in 2026 and 2027?',
  'De norske merverdiavgiftssatsene er 25 % (alminnelig sats for de fleste varer og tjenester), 15 % (mat og drikke), 12 % (persontransport, hotellovernatting, kino og museer) og 0 % (fritatt eller unntatt omsetning).':
    'Norwegian VAT rates are 25% (standard rate for most goods and services), 15% (food and drink), 12% (passenger transport, hotels, cinema, and museums), and 0% (zero-rated or exempt turnover).',
  'Når må bedriften registreres i Merverdiavgiftsregisteret?':
    'When must a business register for VAT in Norway?',
  'Du skal registrere bedriften i Merverdiavgiftsregisteret når avgiftspliktig omsetning overstiger 50 000 kr i løpet av en 12-månedersperiode (140 000 kr for veldedige og allmennyttige organisasjoner).':
    'You must register in the Norwegian VAT Register when taxable turnover exceeds NOK 50,000 over any 12-month period (NOK 140,000 for charitable and non-profit organisations).',
  Beregningsretning: 'Calculation direction',
  'Legg til mva (eks. → inkl.)': 'Add VAT (excl. → incl.)',
  'Trekk ut mva (inkl. → eks.)': 'Extract VAT (incl. → excl.)',
  '25 % – Alminnelig sats': '25% – Standard rate',
  '15 % – Mat og drikke': '15% – Food and drink',
  '12 % – Persontransport, overnatting og kino': '12% – Passenger transport, lodging, and cinema',
  '0 % – Fritatt eller unntatt mva': '0% – Zero-rated or exempt',
  Resultat: 'Result',
  'Beløp inkl. 25 % mva': 'Amount incl. 25% VAT',
  'Merverdiavgift (mva)': 'Value added tax (VAT)',

  'Arbeidsgiveravgift- og lønnskostnadskalkulator': 'Employer’s national insurance & payroll cost calculator',
  'Arbeidsgiveravgift og lønnskostnad (2026–2027)': 'Employer’s AGA & payroll cost (2026–2027)',
  'Arbeidsgiveravgift-kalkulator 2026–2027: total lønnskostnad | Myntos':
    'Norwegian AGA & payroll cost calculator 2026–2027 | Myntos',
  'Se hva en ansatt faktisk koster bedriften i 2026 og 2027 når feriepenger, obligatorisk tjenestepensjon (OTP) og arbeidsgiveravgift i din sone (0 % til 14,1 %) regnes med.':
    'See what an employee actually costs your Norwegian company in 2026 and 2027 including holiday pay, mandatory occupational pension (OTP), and employer’s national insurance (AGA, 0% to 14.1%).',
  'Total årskostnad for en ansatt med feriepenger, OTP og 2026–2027 AGA-soner.':
    'Total annual cost of an employee with holiday pay, OTP, and 2026–2027 AGA zones.',
  'Lønn og AGA': 'Payroll & AGA',
  'Lønn og AGA · 2026–2027-satser': 'Payroll & AGA · 2026–2027 rates',
  'Kjør lønn og a-melding gratis i Myntos →': 'Run payroll and A-melding for free in Myntos →',
  'Hva koster en ansatt utover bruttolønnen i Norge?':
    'How much does an employee cost beyond gross salary in Norway?',
  'I sone 1 (14,1 % arbeidsgiveravgift) med 12 % feriepenger og 2 % OTP utgjør lovpålagte tilleggskostnader omtrent 30,1 % på toppen av avtalt bruttolønn, før eventuelle forsikringer, utstyr og kontorplass.':
    'In Zone 1 (14.1% AGA) with 12% holiday pay and 2% OTP, statutory on-costs add roughly 30.1% on top of gross salary, before insurance, equipment, and office overhead.',
  'Må man betale arbeidsgiveravgift av feriepenger og OTP?':
    'Do employers pay AGA on holiday pay and OTP?',
  'Ja. I Norge beregnes arbeidsgiveravgift både av lønn, feriepenger (når de utbetales) og arbeidsgivers innbetaling til tjenestepensjon (OTP).':
    'Yes. In Norway employer’s national insurance (AGA) is charged on salary, holiday pay (when paid out), and employer pension contributions (OTP).',
  'Hvilke AGA-soner gjelder i Norge i 2026 og 2027?': 'Which AGA zones apply in Norway in 2026 and 2027?',
  'Sone 1 har 14,1 %, sone 1a og 2 har 10,6 %, sone 3 har 6,4 %, sone 4 har 5,1 %, sone 4a (Tromsø og Bodø) har 7,9 %, og sone 5 (Finnmark og Nord-Troms) har 0,0 %.':
    'Zone 1 is 14.1%, Zones 1a and 2 are 10.6%, Zone 3 is 6.4%, Zone 4 is 5.1%, Zone 4a (Tromsø and Bodø) is 7.9%, and Zone 5 (Finnmark and North Troms) is 0.0%.',
  'Avtalt årslønn (brutto kr)': 'Agreed annual gross salary (NOK)',
  'Arbeidsgiveravgiftssone (2026–2027)': 'AGA zone (2026–2027)',
  'Sone 1 (14,1 % – størsteparten av landet)': 'Zone 1 (14.1% – most of Norway)',
  'Sone 1a (10,6 % – inntil fribeløp)': 'Zone 1a (10.6% – up to allowance)',
  'Sone 2 (10,6 % – distriktskommuner)': 'Zone 2 (10.6% – rural municipalities)',
  'Sone 3 (6,4 % – kyst/fjellkommuner)': 'Zone 3 (6.4% – coastal/mountain municipalities)',
  'Sone 4 (5,1 % – Nordland / deler av Troms)': 'Zone 4 (5.1% – Nordland / parts of Troms)',
  'Sone 4a (7,9 % – Tromsø og Bodø)': 'Zone 4a (7.9% – Tromsø and Bodø)',
  'Sone 5 (0,0 % – Finnmark og Nord-Troms)': 'Zone 5 (0.0% – Finnmark and North Troms)',
  Feriepengesats: 'Holiday pay rate',
  '12,0 % (5 uker ferie)': '12.0% (5 weeks’ holiday)',
  '10,2 % (4 uker og 1 dag)': '10.2% (4 weeks and 1 day)',
  '14,3 % (over 60 år, 5 uker)': '14.3% (over age 60, 5 weeks)',
  'OTP-sats (%)': 'OTP pension rate (%)',
  'Total lønnskostnad per år': 'Total annual employer cost',
  'Brutto årslønn': 'Gross annual salary',
  'Arbeidsgiveravgift (lønn, feriepenger og OTP)': 'Employer’s AGA (salary, holiday pay, and OTP)',

  Kjøregodtgjørelsekalkulator: 'Mileage allowance calculator',
  'Kjøregodtgjørelse-kalkulator (2026–2027)': 'Mileage allowance calculator (2026–2027)',
  'Kjøregodtgjørelse 2026–2027: satser og trekkfri del | Myntos':
    'Norwegian mileage allowance calculator 2026–2027 | Myntos',
  'Beregn hvor mye du kan utbetale eller fradragsføre for yrkeskjøring med privatbil i 2026 og 2027, og se nøyaktig splitt mellom skattefri og trekkpliktig del.':
    'Calculate how much you can reimburse or deduct for business driving with a private car in Norway in 2026 and 2027, including the exact split between tax-free and taxable amounts.',
  'Skatteetatens sats (3,50 kr/km) vs. Statens sats (5,30 / 5,71 kr/km) og tillegg.':
    'Skatteetaten rate (NOK 3.50/km) vs. State rate (NOK 5.30 / 5.71/km) and supplements.',
  'Reise og bil': 'Travel & car',
  'Reise og bil · 2026–2027-satser': 'Travel & car · 2026–2027 rates',
  'Se reiseregning og ENK kjørebok i Myntos →': 'See travel claims and ENK mileage log in Myntos →',
  'Hva er satsen for kjøregodtgjørelse i 2026 og 2027?': 'What is the Norwegian mileage rate in 2026 and 2027?',
  'Skatteetatens trekkfrie sats er 3,50 kr/km i 2026 og 2027 (lik for bensin-, diesel- og elbil). Statens reiseregulativ er 5,30 kr/km i 2026 (1,80 kr/km trekkpliktig) og øker til 5,71 kr/km fra 1. januar 2027 (2,21 kr/km trekkpliktig og AGA-pliktig).':
    'Skatteetaten’s tax-free rate is NOK 3.50/km in 2026 and 2027 (same for petrol, diesel, and EV). The State travel rate is NOK 5.30/km in 2026 (NOK 1.80/km taxable) and rises to NOK 5.71/km from 1 January 2027 (NOK 2.21/km taxable and AGA-liable).',
  'Hvilke tillegg er skattefrie ved kjøregodtgjørelse?':
    'Which mileage supplements are tax-free?',
  'Du kan legge til 1,00 kr/km per passasjer på tjenestereise, 1,00 kr/km ved bruk av tilhenger og 1,00 kr/km ved kjøring på skogs- og anleggsvei.':
    'You can add NOK 1.00/km per passenger on business travel, NOK 1.00/km when towing a trailer, and NOK 1.00/km on forest or construction roads.',
  'Hva er grensen for kjørebok i enkeltpersonforetak (ENK)?':
    'What is the annual mileage cap for sole proprietorships (ENK)?',
  'I et ENK kan du bruke standardsatsen på 3,50 kr/km så lenge yrkeskjøringen med privatbilen er under 6 000 km i året. Kjører du 6 000 km eller mer, regnes bilen skattemessig som yrkesbil.':
    'In an ENK you can use the flat NOK 3.50/km deduction as long as business driving with your private car stays below 6,000 km per year. At 6,000 km or more, the car is treated as a business vehicle for tax purposes.',
  'Kjørte kilometer (km)': 'Distance driven (km)',
  'Skatteetatens trekkfrie sats (3,50 kr/km)': 'Skatteetaten tax-free rate (NOK 3.50/km)',
  'Statens reiseregulativ (5,30 kr/km i 2026 / 5,71 kr/km i 2027)':
    'State travel scale (NOK 5.30/km in 2026 / NOK 5.71/km in 2027)',
  'Antall passasjerer på tjenestereise (+1,00 kr/km per stk.)':
    'Number of business passengers (+NOK 1.00/km each)',
  'Tilhenger (+1,00 kr/km)': 'Trailer (+NOK 1.00/km)',
  'Skogs- eller anleggsvei (+1,00 kr/km)': 'Forest or construction road (+NOK 1.00/km)',
  'Samlet kjøregodtgjørelse': 'Total mileage allowance',
  '3,50 kr/km (trekkfritt)': 'NOK 3.50/km (tax-free)',
  'Skattefri (trekkfri) del': 'Tax-free portion',
  'Skatte- og AGA-pliktig overskudd': 'Taxable and AGA-liable excess',
  'For enkeltpersonforetak (ENK) gjelder standardsatsen (3,50 kr/km) kun under 6 000 km yrkeskjøring i året. Ved 6 000 km eller mer regnes bilen som yrkesbil.':
    'For sole proprietorships (ENK), the flat rate (NOK 3.50/km) only applies under 6,000 km of business driving per year. At 6,000 km or more the car is treated as a business vehicle.',

  'Lønn eller utbytte-kalkulator (AS)': 'Salary vs. dividend calculator (AS)',
  'Lønn vs. utbytte-kalkulator for AS (2026–2027)': 'Salary vs. dividend calculator for AS (2026–2027)',
  'Lønn eller utbytte-kalkulator 2026–2027 for AS | Myntos':
    'Norwegian salary vs. dividend calculator 2026–2027 for AS | Myntos',
  'Driver du eget aksjeselskap (AS)? Sammenlign hva som blir igjen på privatkontoen i 2026 og 2027 når overskuddet tas ut som lønn, som utbytte (22 % selskapsskatt + 37,84 % utbytteskatt) eller som en kombinasjon.':
    'Running your own Norwegian AS? Compare what lands in your personal account in 2026 and 2027 when profit is taken as salary, dividend (22% corporate tax + 37.84% dividend tax), or a mix of both.',
  'Sammenlign netto i lomma ved lønn, utbytte eller miks i eget AS (2026–2027).':
    'Compare net take-home pay from salary, dividend, or a mix in your AS (2026–2027).',
  'AS og skatt': 'AS & tax',
  'AS og skatt · 2026–2027-satser': 'AS & tax · 2026–2027 rates',
  'Gratis regnskapsprogram for AS og holding →': 'Free accounting software for AS and holding →',
  'Hva er samlet skatt på utbytte i 2026 og 2027?': 'What is the total tax on dividends in 2026 and 2027?',
  'Først betaler aksjeselskapet 22 % selskapsskatt av overskuddet. Deretter beskattes utbyttet (utover skjermingsfradrag) med 37,84 % (22 % ganget med oppjusteringsfaktoren 1,72). Samlet effektiv marginalskatt på utbytte er dermed 51,52 %.':
    'First the AS pays 22% corporate tax on profits. Then the dividend (above the shielding deduction) is taxed at 37.84% (22% multiplied by the 1.72 upward factor), giving a combined marginal tax rate of 51.52%.',
  'Når lønner det seg med lønn fremfor utbytte i AS?':
    'When does salary beat dividends in a Norwegian AS?',
  'I de fleste soner gir lønn lavere samlet skatt og fulle trygderettigheter (sykepenger og pensjonsopptjening opp til 7,1 G) inntil marginalskatten på lønn passerer samlet utbytteskatt, typisk rundt innslagspunktet for trinn 3 i trinnskatten (725 050 kr i 2026 og 754 050 kr i 2027).':
    'In most AGA zones salary gives lower total tax and full social security rights (sick pay and pension accrual up to 7.1 G) until marginal salary tax exceeds combined dividend tax, typically around bracket 3 of bracket tax (trinnskatt: NOK 725,050 in 2026 and NOK 754,050 in 2027).',
  'Tar kalkulatoren hensyn til skjermingsfradrag og pensjon?':
    'Does the calculator include the shielding deduction and pension?',
  'Kalkulatoren bruker 2026- og 2027-satser for selskapsskatt, arbeidsgiveravgift, alminnelig inntekt, trygdeavgift, trinnskatt og utbytte uten skjermingsfradrag eller andre private fradrag, for å gi et rent sammenligningsgrunnlag.':
    'The calculator uses 2026 and 2027 rates for corporate tax, AGA, ordinary income tax, national insurance, bracket tax, and dividends without the shielding deduction or personal deductions, giving a clean baseline comparison.',
  'Overskudd i selskapet før lønn/skatt (kr)': 'Company profit before salary/tax (NOK)',
  'Bruttolønn i kombinasjonsalternativet (kr)': 'Gross salary in the mix option (NOK)',
  'Beregnet etter valgt års satser uten skjermingsfradrag og andre private fradrag (22 % selskapsskatt, 37,84 % utbytteskatt, trinnskatt og trygdeavgift).':
    'Calculated using the selected year’s rates without the shielding deduction or personal deductions (22% corporate tax, 37.84% dividend tax, bracket tax, and national insurance).',
  'Netto utbetalt på privatkonto (kombinasjon)': 'Net take-home pay (combination)',
  '100 % lønn (netto utbetalt)': '100% salary (net take-home)',
  '100 % utbytte (netto utbetalt)': '100% dividend (net take-home)',
  'Miks: bruttolønn + AGA': 'Mix: gross salary + AGA',
  'Miks: brutto utbytte etter 22 % selskapsskatt': 'Mix: gross dividend after 22% corporate tax',

  'ENK eller AS-kalkulator': 'ENK vs. AS calculator',
  'ENK eller AS-kalkulator (2026–2027)': 'ENK vs. AS calculator (2026–2027)',
  'ENK eller AS-kalkulator 2026–2027: sammenlign skatt | Myntos':
    'ENK vs. AS calculator 2026–2027: compare Norwegian tax | Myntos',
  'Lurer du på om du bør velge ENK eller AS i 2026 eller 2027? Sammenlign samlet skatt når hele overskuddet tas ut privat, og se hvor mye mer du beholder ved å spare overskuddet i et AS (22 % selskapsskatt).':
    'Deciding between ENK and AS in Norway in 2026 or 2027? Compare total tax at 100% personal payout, and see how much more stays invested inside an AS (22% corporate tax).',
  'Sammenlign 2026- og 2027-skatt, netto utbetalt og sparing i selskapet for ENK vs. AS.':
    'Compare 2026 and 2027 tax, net take-home pay, and retained profit for ENK vs. AS.',
  'Selskapsform · 2026–2027-satser': 'Company type · 2026–2027 rates',
  'Se gratis regnskap for AS, ENK og holding →': 'See free accounting for AS, ENK, and holding →',
  'Hva er skatteforskjellen mellom ENK og AS i 2026 og 2027?':
    'What is the tax difference between ENK and AS in 2026 and 2027?',
  'I et ENK beskattes hele næringsoverskuddet personlig hvert år uten minstefradrag og med 10,8 % trygdeavgift i 2026 (10,7 % i 2027), pluss 22 % skatt på alminnelig inntekt og trinnskatt. I et AS får du minstefradrag og 7,6 % trygdeavgift på lønn i 2026 (7,5 % i 2027), men selskapet betaler arbeidsgiveravgift (0–14,1 %). Overskudd som blir stående i AS-et beskattes kun med 22 % selskapsskatt.':
    'In an ENK all annual business profit is taxed personally with no minimum standard deduction (minstefradrag) and 10.8% national insurance in 2026 (10.7% in 2027), plus 22% ordinary income tax and bracket tax. In an AS salary qualifies for the minimum standard deduction and 7.6% national insurance in 2026 (7.5% in 2027) while the company pays AGA (0–14.1%). Profit retained inside the AS is taxed at just 22%.',
  'Når lønner det seg å bytte fra ENK til AS?': 'When is it worth switching from ENK to AS?',
  'AS blir ofte gunstig når du vil begrense personlig økonomisk risiko, når du tjener mer enn du trenger å ta ut privat (slik at overskudd kan reinvesteres etter kun 22 % selskapsskatt), eller når du ønsker fulle arbeidstakerrettigheter som sykepenger fra dag 17 og dagpenger.':
    'An AS often pays off when you want limited personal liability, earn more than you withdraw privately (reinvesting profits after only 22% corporate tax), or want full employee rights such as sick pay from day 17 and unemployment benefits.',
  'Koster regnskapsprogrammet mer for AS enn for ENK i Myntos?':
    'Does Myntos cost more for an AS than an ENK?',
  'Nei. I Myntos er både ENK og AS 0 kr for alltid, inkludert lønn, a-melding, aksjeeierbok, RF-1086, skattemelding og årsregnskap (RR-0002).':
    'No. In Myntos both ENK and AS are NOK 0 forever, including payroll, A-melding, shareholder register, RF-1086, tax returns, and annual accounts (RR-0002).',
  'Årsoverskudd før eierlønn og skatt (kr)': 'Annual profit before owner salary and tax (NOK)',
  'Arbeidsgiveravgiftssone for AS (2026–2027)': 'AGA zone for AS (2026–2027)',
  'Sammenligner ENK (10,8 % trygdeavgift i 2026 / 10,7 % i 2027, uten minstefradrag) mot AS når hele overskuddet tas ut som lønn (7,6 % / 7,5 % trygdeavgift + AGA), samt sparing i AS etter 22 % selskapsskatt.':
    'Compares ENK (10.8% national insurance in 2026 / 10.7% in 2027, no minimum standard deduction) against AS taking 100% as salary (7.6% / 7.5% national insurance + AGA), plus retaining profit in an AS after 22% corporate tax.',
  'Netto utbetalt ved 100 % uttak': 'Net take-home pay at 100% payout',
  'AS (lønn) vs. ENK: se sammenligning under': 'AS (salary) vs. ENK: see comparison below',
  'ENK: netto etter skatt (trygdeavgift)': 'ENK: net after tax (national insurance)',
  'AS: netto utbetalt som lønn (etter AGA og skatt)': 'AS: net take-home as salary (after AGA and tax)',
  'AS: bruttolønn + arbeidsgiveravgift': 'AS: gross salary + employer’s AGA',
  'AS: beholdt i selskapet etter 22 % selskapsskatt': 'AS: retained in company after 22% corporate tax',

  'Timepriskalkulator for konsulenter og frilansere': 'Hourly rate calculator for consultants and freelancers',
  'Timepriskalkulator (AS og ENK)': 'Hourly rate calculator (AS and ENK)',
  'Timepriskalkulator 2026–2027: riktig timepris (AS/ENK) | Myntos':
    'Hourly rate calculator 2026–2027: find your rate (AS and ENK) | Myntos',
  'Finn ut hva du faktisk må ta per time eks. og inkl. mva for å dekke ønsket årslønn, driftskostnader, ferie og ikke-fakturerbar tid i AS eller ENK.':
    'Find out what you need to charge per hour excl. and incl. VAT to cover target annual income, overhead, holiday, and non-billable time in an AS or ENK.',
  'Regn ut nødvendig timepris eks. og inkl. mva fra ønsket årslønn.':
    'Calculate required hourly rate excl. and incl. VAT from target annual income.',
  Fakturering: 'Invoicing',
  'Fakturering · 2026–2027-satser': 'Invoicing · 2026–2027 rates',
  'Send faktura og EHF gratis i Myntos →': 'Send invoices and EHF for free in Myntos →',
  'Hvor mange fakturerbare timer har en konsulent i året?':
    'How many billable hours does a consultant have per year?',
  'Et fullt arbeidsår er rundt 1 700–1 750 timer etter ferie og helligdager, men tid til salg, administrasjon, sykdom og kompetanseheving gjør at mange selvstendige ender på 1 200 til 1 400 fakturerbare timer i året (ca. 28–32 timer i uken over 44 uker).':
    'A full working year is roughly 1,700–1,750 hours after holiday and public holidays, but sales, admin, illness, and learning mean many independents bill 1,200 to 1,400 hours a year (roughly 28–32 hours a week across 44 weeks).',
  'Hvorfor må timeprisen være høyere enn ønsket årslønn delt på 1 750?':
    'Why must your hourly rate exceed target salary divided by 1,750?',
  'I et AS skal timeprisen også dekke 12 % feriepenger, minst 2 % OTP, arbeidsgiveravgift (opptil 14,1 %), forsikringer, programvare, utstyr og perioder uten oppdrag.':
    'In an AS your hourly rate must also cover 12% holiday pay, at least 2% OTP pension, employer’s AGA (up to 14.1%), insurance, software, equipment, and gaps between projects.',
  'Oppgir man timepris med eller uten mva til bedriftskunder?':
    'Should hourly rates be quoted with or without VAT to B2B clients?',
  'Til bedriftskunder (B2B) oppgis timeprisen vanligvis eks. mva, mens priser rettet mot forbrukere (privatpersoner) alltid skal oppgis inkl. 25 % mva.':
    'For business clients (B2B), hourly rates are normally quoted excl. VAT, while prices aimed at consumers must always be shown incl. 25% VAT.',
  'Aksjeselskap (AS – inkl. 12 % feriepenger, 2 % OTP og AGA)':
    'Limited company (AS – incl. 12% holiday pay, 2% OTP, and AGA)',
  'Enkeltpersonforetak (ENK – næringsoverskudd før skatt)':
    'Sole proprietorship (ENK – business profit before tax)',
  'Ønsket årslønn / årsoverskudd før skatt (kr)': 'Target annual salary / pre-tax profit (NOK)',
  'Faste årlige kostnader i bedriften eks. mva (kr)': 'Fixed annual business overhead excl. VAT (NOK)',
  'Fakturerbare timer per uke': 'Billable hours per week',
  'Arbeidsuker per år': 'Working weeks per year',
  'Arbeidsgiveravgiftssone (kun AS)': 'AGA zone (AS only)',
  'Nødvendig timepris eks. mva': 'Required hourly rate excl. VAT',
  'Dagspris eks. mva (7,5 t)': 'Day rate excl. VAT (7.5 hr)',
  'Fakturerbare timer per år': 'Billable hours per year',
  'Nødvendig årsomsetning eks. mva': 'Required annual revenue excl. VAT',
  'Nødvendig snittomsetning per måned': 'Required average monthly revenue',
  'Før tallene rett i et gratis regnskapsprogram':
    'Book your figures straight into a free accounting program',
  'Myntos beregner mva, lønn, arbeidsgiveravgift, kjørebok og skattemelding automatisk til 0 kr for alltid, med direkte innlevering til Altinn.':
    'Myntos calculates VAT, payroll, employer’s AGA, mileage logs, and tax returns automatically for NOK 0 forever, with direct Altinn filing.',
  'Flere gratis regnskapskalkulatorer': 'More free accounting calculators',
};

const PATTERNS: readonly PatternRule[] = [
  KR_AMOUNT_PATTERN,
  {
    pattern: /^([−-])\s*(\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr$/,
    replace: (_m, sign: string, amount: string) => `${sign}${formatEnKr(amount)}`,
  },
  {
    pattern: /^Beløp (inkl\.|eks\.) (\d+(?:,\d+)?) % mva$/,
    replace: (_m, mode: string, rate: string) =>
      `Amount ${mode === 'inkl.' ? 'incl.' : 'excl.'} ${rate.replace(',', '.')}% VAT`,
  },
  {
    pattern: /^Statens reiseregulativ \((\d+(?:,\d+)?)\s*kr\/km i (\d{4})\)$/,
    replace: (_m, rate: string, yr: string) =>
      `Government travel rate (${formatEnKr(rate)}/km in ${yr})`,
  },
  {
    pattern: /^(\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr\/km \(trekkfritt\)$/,
    replace: (_m, rate: string) => `${formatEnKr(rate)}/km (tax-free)`,
  },
  {
    pattern:
      /^(\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr\/km \((\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr trekkfritt\)$/,
    replace: (_m, rate: string, free: string) =>
      `${formatEnKr(rate)}/km (${formatEnKr(free)} tax-free)`,
  },
  {
    pattern:
      /^Beregnet etter (\d{4})-satser uten skjermingsfradrag og andre private fradrag \(22 % selskapsskatt, 37,84 % utbytteskatt, (\d{4}) trinnskatt og trygdeavgift (\d+(?:,\d+)?) %\)\.$/,
    replace: (_m, yr1: string, yr2: string, trygd: string) =>
      `Calculated with ${yr1} rates excluding shield deduction and other personal deductions (22% corporate tax, 37.84% dividend tax, ${yr2} bracket tax, and ${trygd.replace(',', '.')}% national insurance).`,
  },
  {
    pattern:
      /^Sammenligner ENK \((\d+(?:,\d+)?) % trygdeavgift i (\d{4}), uten minstefradrag\) mot AS når hele overskuddet tas ut som lønn \((\d+(?:,\d+)?) % trygdeavgift \+ AGA\), samt sparing i AS etter 22 % selskapsskatt\.$/,
    replace: (_m, trygdEnk: string, yr: string, trygdWage: string) =>
      `Compares ENK (${trygdEnk.replace(',', '.')}% national insurance in ${yr}, no minstefradrag) against AS taking 100% as salary (${trygdWage.replace(',', '.')}% national insurance + AGA), plus retaining profit in an AS after 22% corporate tax.`,
  },
  {
    pattern: /^Samlet effektiv skatt og AGA: (\d+(?:,\d+)?) %$/,
    replace: (_m, pct: string) => `Combined effective tax and AGA: ${pct.replace(',', '.')}%`,
  },
  {
    pattern: /^(\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr \((\d+(?:,\d+)?) %\)$/,
    replace: (_m, amt: string, pct: string) => `${formatEnKr(amt)} (${pct.replace(',', '.')}%)`,
  },
  {
    pattern: /^(\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr \+ (\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr$/,
    replace: (_m, a: string, b: string) => `${formatEnKr(a)} + ${formatEnKr(b)}`,
  },
  {
    pattern: /^(\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr\/mnd \(\+(\d+(?:,\d+)?) % over bruttolønn\)$/,
    replace: (_m, amt: string, pct: string) =>
      `${formatEnKr(amt)}/mo (+${pct.replace(',', '.')}% above gross salary)`,
  },
  {
    pattern: /^(\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr\/t$/,
    replace: (_m, amt: string) => `${formatEnKr(amt)}/hr`,
  },
  {
    pattern: /^(\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr\/t inkl\. (\d+(?:,\d+)?) % mva$/,
    replace: (_m, amt: string, rate: string) =>
      `${formatEnKr(amt)}/hr incl. ${rate.replace(',', '.')}% VAT`,
  },
  {
    pattern: /^(\d+(?:[\s\u00a0]\d{3})*) timer$/,
    replace: (_m, hrs: string) => `${hrs.replace(/[\s\u00a0]+/g, ',')} hours`,
  },
  {
    pattern: /^Netto utbetalt ved 100 % uttak \((\d{4})\)$/,
    replace: 'Net take-home pay at 100% payout ($1)',
  },
  {
    pattern: /^ENK: netto etter skatt \((\d+(?:,\d+)?) % trygdeavgift\)$/,
    replace: (_m, pct: string) =>
      `ENK: net after tax (${pct.replace(',', '.')}% national insurance)`,
  },
  {
    pattern: /^AS gir (\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr mer utbetalt enn ENK i denne sonen$/,
    replace: (_m, amt: string) =>
      `AS yields ${formatEnKr(amt)} more take-home pay than ENK in this zone`,
  },
  {
    pattern:
      /^ENK gir (\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr mer ved 100 % uttak; AS gir 22 % skatt på spart overskudd$/,
    replace: (_m, amt: string) =>
      `ENK yields ${formatEnKr(amt)} more at 100% payout; AS taxes retained profit at 22%`,
  },
];

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
