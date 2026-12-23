import type { TranslationBundle } from '../../types';
import { PUBLIC_SHARED_EXACT } from "./public_shared";

/**
 * English translations for `/voec-og-importmva/` (VOEC and import VAT guide).
 */
const EXACT: Record<string, string> = {
  ...PUBLIC_SHARED_EXACT,
  "Søk i Kontohjelp": "Search Account Help",
  'VOEC og import-mva for bedrifter | Myntos': 'VOEC and import VAT for businesses | Myntos',
  'VOEC og import-mva': 'VOEC and import VAT',
  'VOEC og import-mva for norske bedrifter': 'VOEC and import VAT for Norwegian businesses',
  'Hvorfor du ikke får mva-fradrag for 25 % «Sales tax» (VOEC) fra Alibaba, AliExpress og andre utenlandske nettbutikker, og hvordan du unngår å betale unødvendig mva neste gang.':
    'Why you cannot deduct 25% "Sales tax" (VOEC) from Alibaba, AliExpress, and other foreign webshops, and how to avoid paying non-deductible VAT next time.',
  'Kort oppsummert: VOEC gjelder bare forbrukere': 'In short: VOEC applies only to consumers',
  '(VAT On E-Commerce) er Skatteetatens ordning der utenlandske markedsplasser krever inn 25 % norsk mva i kassen på varer under':
    '(VAT On E-Commerce) is Skatteetaten\'s scheme where foreign marketplaces collect 25% Norwegian VAT at checkout on goods priced under',
  '3 000 kr per vare': 'NOK 3,000 per item',
  'solgt til privatpersoner. Næringsdrivende er unntatt fra ordningen og har':
    'sold to private consumers. Businesses are excluded from the scheme and are',
  'ikke lov til å kreve mva-fradrag': 'not allowed to claim input VAT deduction',
  'for VOEC-mva på mva-meldingen.': 'for VOEC VAT on the VAT return.',
  'Ble ordren likevel belastet med VOEC-mva, fører du hele beløpet med':
    'If an order was still charged VOEC VAT, post the entire amount with',
  'mva-kode 0': 'VAT code 0',
  'som vanlig driftskostnad (du beholder skattefradraget på hele beløpet).':
    'as an ordinary operating expense (you keep the income-tax deduction on the full amount).',
  'Slik unngår du VOEC ved fremtidige kjøp': 'How to avoid VOEC on future purchases',
  '1. Registrer selskapets org.nr. hos nettbutikken':
    '1. Register your company org. number with the webshop',
  'Legg inn firmanavn og norsk organisasjonsnummer (med MVA) i skatte- eller bedriftsprofilen hos markedsplassen (for eksempel under':
    'Add your company name and Norwegian organisation number (with MVA) in the marketplace\'s tax or business profile (for example under',
  'Tax Information': 'Tax Information',
  'VAT exemption': 'VAT exemption',
  'på Alibaba). Da faktureres du med': 'on Alibaba). You will then be billed at',
  '0 % mva': '0% VAT',
  'i kassen.': 'at checkout.',
  '2. Bruk firmanavn og org.nr. som mottaker på forsendelsen':
    '2. Use company name and org. number as recipient on the shipment',
  'Står pakken bare i ditt privatnavn, fortoller speditøren (DHL, Posten, UPS, FedEx) varen som privatimport. Sørg for at selskapets navn og org.nr. står på ordren og leveringsadressen før varen ankommer Norge.':
    'If the parcel only carries your personal name, the carrier (DHL, Posten, UPS, FedEx) clears it as a private import. Make sure the company name and org. number appear on the order and shipping address before the shipment reaches Norway.',
  '3. Før innførselsmva fra tolldeklarasjonen (kode 81)':
    '3. Report import VAT from the customs declaration (code 81)',
  'Er selskapet mva-registrert, betaler du ikke innførselsmva til speditøren. Du henter deklarasjonsoversikten fra Altinn under':
    'If the company is VAT-registered, you do not pay import VAT to the carrier. Fetch the customs declaration summary from Altinn under',
  'Toll og mva': 'Customs and VAT',
  'og fører': 'and post',
  'mva-kode 81': 'VAT code 81',
  '. 25 % innførselsmva beregnes og trekkes fra i samme mva-melding, slik at netto mva-kostnad blir':
    '. 25% import VAT is calculated and deducted on the same VAT return, making the net VAT cost',
  'Sjekk også kravene til gyldig bilag': 'Also check valid voucher requirements',
  'En e-post som bare sier at betalingen er mottatt (for eksempel uten varelinjer eller med':
    'An email that only confirms payment was received (for example without line items or showing',
  'Item subtotal USD 0.00': 'Item subtotal USD 0.00',
  ') oppfyller ikke bokføringsforskriften § 5-1-1 nr. 3 om å vise hva som faktisk ble kjøpt.':
    ') does not satisfy Norwegian bokføringsforskriften § 5-1-1 no. 3 requiring a specification of what was actually bought.',
  'Commercial Invoice': 'Commercial Invoice',
  'Tax Invoice (PDF)': 'Tax Invoice (PDF)',
  'fra leverandørens ordreside.': 'from the supplier\'s order page.',
  'Sjekk at firmanavn står som kjøper på kjøp over':
    'Check that the company name appears as buyer on purchases over',
  'Ta vare på': 'Keep the',
  tolldeklarasjonen: 'customs declaration',
  'fra Altinn eller speditør ved vareimport uten VOEC (§ 5-5-2).':
    'from Altinn or the carrier when importing goods without VOEC (§ 5-5-2).',
  'Bokfør det faktiske NOK-beløpet som ble trukket fra konto (inkl. kortgebyr og vekslingspåslag). Har du PSD2-bankkobling i Myntos, henter KI beløpet automatisk fra banken.':
    'Post the exact NOK amount debited from your account (including card fees and FX spread). If you have PSD2 bank sync enabled in Myntos, AI fetches the charged amount automatically from your bank.',
  'Hvilken mva-kode gjelder ved kjøp fra utlandet?':
    'Which VAT code applies to foreign purchases?',
  Situasjon: 'Scenario',
  'Mva-kode i Myntos': 'VAT code in Myntos',
  'Hva skjer med mvaen?': 'How VAT is handled',
  'Varekjøp belastet med VOEC-mva': 'Goods purchase charged with VOEC VAT',
  '25 % «Sales tax» / «VOEC ID» på varer under 3 000 kr/stk':
    '25% "Sales tax" / "VOEC ID" on items under NOK 3,000 each',
  'Ingen mva-fradrag. Hele beløpet (inkl. VOEC-mva) føres som kostnad.':
    'No VAT deduction. The full amount (incl. VOEC VAT) is expensed.',
  'Vareimport uten VOEC (mva-registrert)': 'Goods import without VOEC (VAT-registered)',
  'Fortollet på selskapets org.nr.': 'Cleared on the company\'s org. number',
  'på faktura +': 'on invoice +',
  'på tolldeklarasjon': 'on customs declaration',
  'Selve leverandørfakturaen føres med kode 0. Innførselsmva føres fra Altinn under':
    'The supplier invoice itself is posted with code 0. Import VAT is posted from Altinn under',
  '(netto 0 kr).': '(NOK 0 net).',
  'Vareimport uten VOEC (ikke mva-registrert)': 'Goods import without VOEC (not VAT-registered)',
  'Speditør eller Tolletaten fakturerer mva': 'Carrier or Norwegian Customs bills VAT',
  'Både varefaktura og tollregning føres som kostnad med kode 0. Ta vare på tolldeklarasjonen for senere tilbakegående oppgjør (§ 8-6).':
    'Both the goods invoice and the customs bill are expensed with code 0. Keep the customs declaration for future retroactive VAT recovery (§ 8-6).',
  'Utenlandske tjenester og programvare (SaaS)': 'Foreign services and software (SaaS)',
  'Fjernleverbare tjenester, mva-registrert': 'Remotely deliverable services, VAT-registered',
  'Omvendt avgiftsplikt (25 % beregnet og trukket fra samtidig på mva-meldingen = netto 0 kr).':
    'Reverse charge (25% calculated and deducted simultaneously on the VAT return = NOK 0 net).',
  'Hvorfor ble ordren på over 3 000 kr likevel belastet med VOEC-mva?':
    'Why was an order over NOK 3,000 still charged VOEC VAT?',
  '3 000-kronersgrensen i VOEC gjelder per enkeltvare (ekskl. frakt), ikke per samlet ordre. Kjøper du for eksempel 10 komponenter til 500 kr per stykk (totalt 5 000 kr), ligger hver enkeltvare under 3 000 kr, og nettbutikken krever inn 25 % VOEC-mva med mindre selskapets organisasjonsnummer er registrert på kontoen.':
    'The NOK 3,000 VOEC limit applies per individual item (excl. shipping), not per combined order. If you buy 10 components at NOK 500 each (NOK 5,000 total), each item is under NOK 3,000, so the webshop charges 25% VOEC VAT unless your company organisation number is registered on the account.',
  'Mister jeg skattefradraget når mva-koden settes til 0?':
    'Do I lose the income-tax deduction when VAT code is set to 0?',
  'Nei. Mva-kode 0 betyr bare at du ikke krever fradrag for 25 % merverdiavgift på mva-meldingen. Hele beløpet (inkludert VOEC-mvaen og eventuelle kortgebyrer som ble trukket fra konto) føres som en fradragsberettiget driftskostnad og reduserer selskapets skattepliktige resultat.':
    'No. VAT code 0 only means you do not claim input VAT on the VAT return. The entire amount (including VOEC VAT and any card fees debited from your account) is booked as a deductible business expense, reducing taxable profit.',
  'Kan jeg få tilbake VOEC-mva som allerede er betalt?':
    'Can I get back VOEC VAT that was already paid?',
  'Skatteetaten tillater ikke fradrag for VOEC-mva på mva-meldingen. Den eneste muligheten for å få VOEC-mva refundert er å kontakte selgeren eller markedsplassen direkte, oppgi selskapets organisasjonsnummer og be om refusjon av forbrukermvaen. Dersom selgeren avslår, føres hele beløpet som kostnad med mva-kode 0.':
    'Skatteetaten does not permit deducting VOEC VAT on the VAT return. The only way to recover VOEC VAT is to contact the seller or marketplace directly, provide your company organisation number, and request a refund of the consumer VAT. If they decline, expense the full amount with VAT code 0.',
  'Hva skjer hvis speditøren (DHL, Posten, UPS) krever innførselsmva av meg privat?':
    'What happens if the carrier (DHL, Posten, UPS) bills me privately for import VAT?',
  'Mva-registrerte selskaper skal ikke betale innførselsmva til speditøren, men beregne og trekke den fra på mva-meldingen (kode 81) ut fra tolldeklarasjonen i Altinn. Oppgi alltid firmanavn og organisasjonsnummer som mottaker ved bestilling, og gi beskjed til speditøren før fortolling slik at deklarasjonen blir utstedt på selskapets org.nr.':
    'VAT-registered companies should not pay import VAT to the carrier, but self-assess and deduct it on the VAT return (code 81) from the Altinn customs declaration. Always put the company name and org. number as recipient when ordering, and notify the carrier before customs clearance so the declaration is issued to your company org. number.',
  'Hvorfor holder ikke alltid en videresendt e-post fra Alibaba eller nettbutikken som bilag?':
    'Why is a forwarded email from Alibaba or a webshop not always a valid voucher?',
  'Bokføringsforskriften § 5-1-1 krever at bilaget viser selger, kjøper (ved kjøp over 1 000 kr), dato, totalbeløp og hva som faktisk ble kjøpt (ytelsens art og omfang). E-poster som bare bekrefter betaling (for eksempel med «Item subtotal USD 0.00» uten varelinjer) er ikke gyldige bilag alene. Last ned den faktiske handelsfakturaen (Commercial Invoice / Tax Invoice PDF) fra nettbutikken.':
    'Norwegian bokføringsforskriften § 5-1-1 requires a voucher to show seller, buyer (for purchases over NOK 1,000), date, total amount, and what was actually purchased. Emails that only confirm payment (for example showing "Item subtotal USD 0.00" with no item lines) are not valid vouchers on their own. Download the actual Commercial Invoice or Tax Invoice PDF from the webshop.',
  'Klar til å føre bilaget?': 'Ready to post the voucher?',
  'Hent tolldeklarasjoner fra Altinn under Toll og mva, eller gå tilbake til innboksen for å fullføre bokføringen.':
    'Fetch customs declarations from Altinn under Customs and VAT, or return to Inbox to finish booking.',
  'Åpne Toll og mva': 'Open Customs and VAT',
  'Tilbake til Innboks': 'Back to Inbox',
};

const bundle: TranslationBundle = { exact: EXACT };
export default bundle;
