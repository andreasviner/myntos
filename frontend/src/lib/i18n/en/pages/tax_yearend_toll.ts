/**
 * English translations for the customs tab on `/toll-og-mva/`: the form's fields and
 * hints, and what the API says about each row in a file from Tolletaten.
 */

import type { PatternRule, TranslationDict } from '../../types';

export const TOLL_EXACT: TranslationDict = {
  'Innførselsmva beregnes av verdien på varene pluss toll og andre avgifter. Begge tallene står i deklarasjonen.':
    'Import VAT is calculated from the value of the goods plus duty and other charges. Both amounts are in the declaration.',
  'Tollverdi (NOK)': 'Customs value (NOK)',
  'Statistisk verdi i rubrikk 46. Frakt til Norge er vanligvis med her.':
    'Statistical value in box 46. Freight to Norway is normally included.',
  'Toll og andre avgifter (NOK)': 'Duty and other charges (NOK)',
  'Rubrikk 47: toll, særavgifter og forskningsavgift. Regnes med i mva-grunnlaget.':
    'Box 47: duty, excise duties and research levy. Included in the VAT basis.',
  'Avansert: frakt og eget mva-grunnlag': 'Advanced: freight and your own VAT basis',
  'Frakt (NOK)': 'Freight (NOK)',
  'Bare når frakten skal føres som kostnad sammen med deklarasjonen. Regnes ikke med i mva-grunnlaget.':
    'Only when freight is to be posted as a cost together with the declaration. Not included in the VAT basis.',
  'Eget mva-grunnlag (NOK)': 'Your own VAT basis (NOK)',
  'La feltet stå tomt til vanlig. Loven har egne regler for kunst og antikviteter, tanntekniske produkter, varer som kommer tilbake etter reparasjon og skadde varer (mval. § 4-11). Regn ut grunnlaget selv for disse, så brukes beløpet som det står.':
    'Normally left empty. The law has separate rules for art and antiques, dental products, goods returned after repair and damaged goods (VAT Act § 4-11). Work out the basis yourself for these, and the amount is used as it is.',
  'Last opp deklarasjonsoversikt i XML, CSV (semikolon eller komma) eller ZIP fra Altinn og Tolletaten. Utførsel, omberegninger og varer på tollager hoppes over. Forhåndsvis først for å kontrollere koder og grunnlag.':
    'Upload a declaration summary in XML, CSV (semicolon or comma), or ZIP from Altinn and Norwegian Customs. Exports, corrections and goods in a customs warehouse are skipped. Preview first to check codes and basis.',

  // The table of registered declarations
  'Mva-grunnlag': 'VAT basis',
  'Mangler svar': 'Needs an answer',
  'Svar under': 'Answer below',
  'Endre grunnlag': 'Change basis',
  'Lagre grunnlag': 'Save basis',
  'Alt er toll og avgifter': 'All of it is duty and charges',
  'Alt er frakt': 'All of it is freight',
  'Verdien er allerede hele grunnlaget': 'The value is already the whole basis',
  'Bare noe av det er toll og avgifter (NOK)': 'Only some of it is duty and charges (NOK)',
  'Lagre beløpet': 'Save the amount',
  'Ja, bokfør bare mva': 'Yes, post only the VAT',
  'Nei, før kostnaden også': 'No, post the cost too',
  'La feltet stå tomt for å bruke verdi pluss toll og avgifter.':
    'Leave empty to use value plus duty and charges.',
  'Kunne ikke lagre mva-grunnlaget.': 'Could not save the VAT basis.',

  // Who is owed duty and freight, and reversing a booked declaration
  Tolletaten: 'Norwegian Customs',
  'Vet ikke ennå': 'Do not know yet',
  'Henter leverandører …': 'Loading suppliers …',
  'Kunne ikke hente leverandørene.': 'Could not load the suppliers.',
  'Kunne ikke registrere Tolletaten som leverandør.':
    'Could not add Norwegian Customs as a supplier.',
  'Hvorfor reverseres det?': 'Why is it reversed?',
  'Reverser bilaget': 'Reverse the voucher',
  'Kunne ikke reversere bilaget.': 'Could not reverse the voucher.',
  'Åpne manuelt bilag': 'Open manual journal entry',
  'Åpne Periodelås': 'Open Period lock',

  // Proportional VAT (mval. § 8-2) supplier selection for account 2400
  'Hvem skal ha betalt på konto 2400?': 'Who is owed on account 2400?',
  'Leverandørgjeld på konto 2400 må knyttes til en leverandør slik at hovedboken og leverandørreskontroen stemmer overens. Velg leverandør, opprett en ny, eller bruk konto 2990 inntil du vet hvem det er.':
    'Accounts payable on account 2400 must be linked to a supplier so the general ledger and the supplier ledger agree. Choose a supplier, add a new one, or use account 2990 until you know who is owed.',
  'Velg leverandør': 'Select supplier',
  'Bruk konto 2990 inntil videre': 'Use account 2990 for now',
  'Velger du konto 2990 (Annen kortsiktig gjeld), unngår du at konto 2400 og leverandørreskontroen kommer i utakt frem til du vet hvem som skal ha betalt.':
    'If you choose account 2990 (Other short-term liabilities), account 2400 and the supplier ledger stay in sync until you know who is owed.',

  // Rows in a file or an overview from Altinn
  'Omberegning (hoppet over)': 'Correction (skipped)',
  'Hoppet over': 'Skipped',
  'utførsel/eksport, ikke innførselsmva': 'Export, no import VAT',
  'deklarasjonsnummeret finnes allerede': 'The declaration number already exists',
  'deklarasjonsnummeret står flere ganger med ulike beløp. Bare den første linjen er tatt med, så kontroller mva-grunnlaget':
    'The declaration number is listed several times with different amounts. Only the first line is used, so check the VAT basis',
  'selskapet var ikke mva-registrert på datoen. Da ble mva betalt ved innførselen, og den skal ikke føres med kode 81 til 85':
    'The company was not VAT-registered on that date. VAT was then paid at import, and must not be posted with codes 81 to 85',
  'lagt inn på tollager. Mva beregnes først når varen tas ut':
    'Placed in a customs warehouse. VAT is only calculated when the goods are taken out',
  'midlertidig innførsel: satt til kode 85 (nullsats), som er det vanlige. Kontroller koden før du bokfører':
    'Temporary import: set to code 85 (zero rate), which is usual. Check the code before posting',
  'gjeninnførsel: satt til kode 85 (nullsats), som er det vanlige. Kontroller koden og grunnlaget før du bokfører':
    'Re-import: set to code 85 (zero rate), which is usual. Check the code and the basis before posting',
};

export const TOLL_PATTERNS: readonly PatternRule[] = [
  {
    pattern: /^omberegning av (.+)\. Rett mva i terminen for den opprinnelige deklarasjonen$/,
    replace: (_match: string, original: string) =>
      `Correction of ${original === 'en tidligere deklarasjon' ? 'an earlier declaration' : original}. Correct the VAT in the period of the original declaration`,
  },
  {
    pattern: /^ukjent ekspedisjonstype for (.+)$/,
    replace: 'Unknown type of declaration for $1',
  },
  {
    pattern: /^ugyldig beløp for toll og avgifter for (.+)$/,
    replace: 'Invalid amount for duty and charges for $1',
  },
];
