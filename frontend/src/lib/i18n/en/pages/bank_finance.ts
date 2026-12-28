/**
 * English translations for bank, payments, corporate cards, payment settlements &
 * Z-reports, budgets, cash flow forecast, loans & dividends, and securities & wealth.
 *
 * Routes: `/bank/`, `/betalinger/`, `/firmakort/`, `/oppgjor/`, `/budsjett/`,
 * `/likviditet/`, `/laan/`, `/verdipapirer/`.
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { translateScaPrefix } from '../helpers';

const NB_MONTH_LOWER_TO_EN: Record<string, string> = {
  januar: 'January',
  februar: 'February',
  mars: 'March',
  april: 'April',
  mai: 'May',
  juni: 'June',
  juli: 'July',
  august: 'August',
  september: 'September',
  oktober: 'October',
  november: 'November',
  desember: 'December',
};

const NB_DIVIDEND_KIND_TO_EN: Record<string, string> = {
  'Ordinært utbytte': 'Ordinary dividend',
  Tilleggsutbytte: 'Additional dividend',
  'Ekstraordinært utbytte': 'Extraordinary dividend',
};

const NB_REPAYMENT_TO_EN: Record<string, string> = {
  Annuitetslån: 'Annuity loan',
  Serielån: 'Serial loan',
  Avdragsfritt: 'Interest-only',
  'Fleksibelt lån': 'Flexible loan',
};

const NB_LOAN_EVENT_TO_EN: Record<string, string> = {
  Utbetaling: 'Drawdown',
  Utvidelse: 'Expansion',
  Termin: 'Instalment',
  'Ekstra avdrag': 'Extra repayment',
  'Renter og gebyr': 'Interest & fees',
  'Renter (lagt til lån)': 'Interest (added to loan)',
  'Påløpte renter (2960)': 'Accrued interest (2960)',
};

const NB_BUDGET_KIND_TO_EN: Record<string, string> = {
  Resultat: 'Income statement',
  Balanse: 'Balance sheet',
  Likviditet: 'Cash flow',
};

const NB_MONTHS_SHORT: Record<string, string> = {
  'jan.': 'Jan',
  'feb.': 'Feb',
  'mar.': 'Mar',
  'apr.': 'Apr',
  mai: 'May',
  'jun.': 'Jun',
  'jul.': 'Jul',
  'aug.': 'Aug',
  'sep.': 'Sep',
  'okt.': 'Oct',
  'nov.': 'Nov',
  'des.': 'Dec',
};

function translateDateSegment(text: string): string {
  return text.replace(
    /\b(\d{1,2})\.\s+(jan\.|feb\.|mar\.|apr\.|mai|jun\.|jul\.|aug\.|sep\.|okt\.|nov\.|des\.)\s+(\d{4})\b/gi,
    (_m, d, mon, y) => `${d} ${NB_MONTHS_SHORT[mon.toLowerCase()] ?? mon} ${y}`,
  );
}

const ITEM_KIND_EN: Record<string, string> = {
  Leverandørfaktura: 'Supplier invoice',
  Nettolønn: 'Net salary',
  'Forskuddstrekk (Skatteetaten)': 'Withholding tax (Skatteetaten)',
  Merverdiavgift: 'VAT',
  Skatt: 'Tax',
  'Manuell betaling': 'Manual payment',
};

const PSD2_KIND_EN: Record<string, string> = {
  'Utland / valuta': 'International / FX',
  Lønnsutbetaling: 'Payroll payment',
  Innenlandsbetaling: 'Domestic payment',
};

const PSD2_STATUS_EN: Record<string, string> = {
  'Klar for godkjenning': 'Ready for approval',
  'Venter på 2. godkjenner': 'Awaiting 2nd approver',
  'Godkjent (BankID)': 'Approved (BankID)',
  'Planlagt i bank': 'Scheduled in bank',
  'Under behandling i bank': 'Processing in bank',
  Betalt: 'Paid',
  Avvist: 'Rejected',
  Kansellert: 'Cancelled',
  'Krever handling': 'Action required',
  'Feilet ved opprettelse': 'Failed on creation',
};

const BUDGET_SIDE_EN: Record<string, string> = {
  inntekt: 'income',
  kostnad: 'expense',
  eiendel: 'asset',
  'EK/gjeld': 'equity/liability',
};

const RULE_DIR_EN: Record<string, string> = {
  'Inn på konto': 'Into account',
  'Ut fra konto': 'Out of account',
  'Inn og ut': 'In and out',
};

const EXACT: Record<string, string> = {
  // --- Context-specific overrides for bank & finance pages ---
  Inngående: 'Opening',
  Utgående: 'Closing',
  Termin: 'Instalment',

  // --- /bank/ (static markup & attributes) ---
  'Bank | Myntos': 'Bank reconciliation | Myntos',
  'Last opp kontoutskrift (camt.053) fra nettbanken og avstem bevegelsene mot bilag og fakturaer.':
    'Upload a bank statement (camt.053) from online banking and reconcile transactions against vouchers and invoices.',
  'Last opp kontoutskrift (camt.053 eller CSV) fra nettbanken, eller la Myntos hente bevegelser direkte fra banken med PSD2, og avstem mot bilag og fakturaer.':
    'Upload a bank statement (camt.053 or CSV) from online banking, or let Myntos fetch transactions directly from your bank via PSD2, and reconcile against vouchers and invoices.',
  'Avstem bankbevegelser mot bilag og fakturaer, eller importer kontoutskrift (camt.053 eller CSV).':
    'Reconcile bank transactions against vouchers and invoices, or import a bank statement (camt.053 or CSV).',
  'Hentes automatisk i bakgrunnen og ved åpning. Ingen duplikater.':
    'Fetched automatically in the background and on load. No duplicates.',
  'Last opp camt.053 eller CSV fra nettbanken': 'Upload camt.053 or CSV from online banking',
  'Foreslår kategori, mva-kode og tekst på uavstemte linjer':
    'Suggests category, VAT code, and description on unreconciled lines',
  'Oversikt og nedlasting av importerte filer og PSD2-uttrekk':
    'Overview and download of imported files and PSD2 syncs',
  'Vis alle': 'Show all',
  'Flere valg': 'More actions',
  'Slik fungerer bankavstemmingen': 'How bank reconciliation works',
  'Hver bevegelse på kontoen settes ved siden av bilagene som allerede er ført, så du ser hva som er forklart og hva som mangler. Ingenting bokføres automatisk uten at du bekrefter det.':
    'Each bank account transaction is placed alongside existing vouchers so you can see what is accounted for and what is missing. Nothing is posted automatically without your confirmation.',
  'Henter bankavstemming …': 'Loading bank reconciliation …',
  'Importer kontoutskrift': 'Import bank statement',
  'Fil fra nettbanken (camt.053)': 'Online banking file (camt.053)',
  'Fil fra nettbanken (camt.053 eller CSV)': 'Online banking file (camt.053 or CSV)',
  'Velg camt.053-fil fra nettbanken, eller dra den hit':
    'Choose a camt.053 file from online banking, or drag it here',
  'Velg camt.053- eller CSV-fil fra nettbanken, eller dra den hit':
    'Choose a camt.053 or CSV file from online banking, or drag it here',
  'XML-fil (.xml) fra nettbanken · Klikk for å velge fil':
    'XML file (.xml) from online banking · Click to choose a file',
  'ISO 20022 XML (.xml) eller CSV (.csv) fra nettbanken · Klikk for å velge fil':
    'ISO 20022 XML (.xml) or CSV (.csv) from online banking · Click to choose a file',
  'Samme fil to ganger blir ikke importert to ganger, og en utskrift som overlapper en du alt har lastet opp, legger bare til det som er nytt. En fil som ikke går opp mot sin egen saldo, blir avvist.':
    'Uploading the same file twice will not create duplicates, and a statement overlapping one you already uploaded only adds new transactions. A file that does not reconcile with its own balance is rejected.',
  'Samme fil to ganger blir ikke importert to ganger, og en utskrift som overlapper en du alt har lastet opp eller hentet med PSD2, legger bare til det som er nytt. En camt.053-fil som ikke går opp mot sin egen saldo, blir avvist; for CSV ser du en forhåndsvisning før du importerer.':
    'Uploading the same file twice will not create duplicates, and a statement overlapping one you already uploaded or fetched via PSD2 only adds new transactions. A camt.053 file that does not reconcile with its own balance is rejected; for CSV you see a preview before importing.',
  'Forhåndsvisning av CSV': 'CSV preview',
  'Bankkonto i selskapet': 'Company bank account',
  'Valutakurs til NOK (valgfritt)': 'Exchange rate to NOK (optional)',
  'Hentes automatisk fra Norges Bank': 'Fetched automatically from Norges Bank',
  'før du importerer CSV-filen.': 'before importing the CSV file.',
  'Hopp over linjer som allerede finnes på kontoen (samme dato og beløp)':
    'Skip lines that already exist on this account (same date and amount)',
  'Beskrivelse og motpart': 'Description and counterparty',
  'Tilpass kolonner (avansert)': 'Customise columns (advanced)',
  'Myntos kjenner igjen kolonnene automatisk for vanlige norske banker. Juster bare hvis forhåndsvisningen over ser feil ut.':
    'Myntos detects columns automatically for common Norwegian banks. Only adjust if the preview above looks wrong.',
  Skilletegn: 'Delimiter',
  Automatisk: 'Automatic',
  'Semikolon (;)': 'Semicolon (;)',
  'Komma (,)': 'Comma (,)',
  Tabulator: 'Tab',
  'Beløp (samlet kolonne)': 'Amount (single column)',
  'Inn på konto (hvis delt)': 'Into account (if split)',
  'Ut fra konto (hvis delt)': 'Out of account (if split)',
  'Beskrivelse / tekst': 'Description / text',
  'KID (valgfritt)': 'KID (optional)',
  'Arkivreferanse (valgfritt)': 'Archive reference (optional)',
  'Saldo (valgfritt)': 'Balance (optional)',
  'Snu fortegn på beløp (hvis utgifter står som positive tall)':
    'Invert amount sign (if expenses are shown as positive numbers)',
  'Oppdater forhåndsvisning': 'Refresh preview',
  'Legg til kontoen under Selskapet': 'Add the account under Company',
  'Bevegelser på kontoen': 'Account transactions',
  'Ikke avstemt': 'Unreconciled',
  'Bokfør alle forslag': 'Post all suggestions',
  Bankregler: 'Bank rules',
  'Regler foreslår kategori, mva-kode og tekst for uavstemte banklinjer som ikke alt har et bilags- eller fakturatreff. Ingenting bokføres før du godkjenner forslaget.':
    'Rules suggest a category, VAT code, and description for unreconciled bank lines that do not already match a voucher or invoice. Nothing is posted until you approve the suggestion.',
  'Legg til standardregler': 'Add default rules',
  'Ny bankregel': 'New bank rule',
  'F.eks. Bankgebyr': 'E.g. Bank fee',
  'Lavest tall prøves først.': 'Lowest number is evaluated first.',
  'Ut fra konto': 'Out of account',
  'Inn på konto': 'Into account',
  'Tekst inneholder': 'Text contains',
  'F.eks. gebyr': 'E.g. fee',
  'Sjekkes mot melding, motpart og tilleggstekst.':
    'Checked against remittance info, counterparty, and additional text.',
  'Motpart inneholder': 'Counterparty contains',
  'F.eks. DNB': 'E.g. DNB',
  'Minstebeløp (kr, valgfritt)': 'Minimum amount (NOK, optional)',
  'Maksbeløp (kr, valgfritt)': 'Maximum amount (NOK, optional)',
  'Mva-kode (valgfritt)': 'VAT code (optional)',
  'Uten valgt mva-kode bokføres regelen med kode 0 (ingen mva-fradrag), fordi en banklinje ikke er et mva-bilag.':
    'Without a selected VAT code, the rule posts with code 0 (no VAT deduction), because a bank line is not a VAT voucher.',
  'Motpart (valgfritt)': 'Counterparty (optional)',
  'Beskrivelsesmal (valgfritt)': 'Description template (optional)',
  'F.eks. Bankgebyr {motpart}': 'E.g. Bank fee {motpart}',
  'Valgfrie plassholdere:': 'Optional placeholders:',
  'Aktiv regel (foreslås på uavstemte linjer)': 'Active rule (suggested on unreconciled lines)',
  'Lagre bankregel': 'Save bank rule',
  'Ingen bankregler ennå. Bruk «Legg til standardregler» for å komme raskt i gang med bankgebyr og renter, eller opprett din egen regel.':
    'No bank rules yet. Use "Add default rules" to get started quickly with bank fees and interest, or create your own rule.',
  'Importerte kontoutskrifter': 'Imported bank statements',
  'Nye linjer': 'New lines',
  'Fordel på flere fakturaer': 'Allocate across multiple invoices',
  'Hva skal gjøres opp?': 'What should be settled?',
  'Kundefakturaer (konto 1500)': 'Customer invoices (account 1500)',
  'Leverandørkreditnotaer (konto 2400)': 'Supplier credit notes (account 2400)',
  'Henter åpne fakturaer …': 'Loading open invoices …',
  'Banklinje:': 'Bank line:',
  'Fordelt:': 'Allocated:',
  'Gjenstår:': 'Remaining:',
  'Bokfør overbetaling på egen restkonto': 'Post overpayment to a separate remainder account',
  'Restkonto for overbetaling': 'Remainder account for overpayment',
  'Standard er 2900 Forskudd fra kunder, slik at beløpet vises som gjeld til kunden til det tilbakebetales eller motregnes.':
    'Default is 2900 Customer advances, so the amount is recorded as owed to the customer until refunded or offset.',
  'Standardtekst brukes hvis tomt': 'Default description used if blank',
  'Bokfør fordeling': 'Post allocation',
  'Del opp i sammensatt bilag': 'Split into compound voucher',
  'Passer for oppgjør som blander inntekter og trekk på samme overføring, som melke- eller slakteoppgjør (Tine, Fatland, Felleskjøpet) eller utbetalinger fra Vipps og Stripe etter gebyr. Netto av linjene må stemme med banklinjen på øret.':
    'Suitable for settlements combining income and deductions in one transfer, such as milk or slaughter settlements (Tine, Fatland, Felleskjøpet) or payouts from Vipps and Stripe after fees. The net total of the lines must match the bank line to the exact øre.',
  'Motpart for hele bilaget (valgfritt)': 'Counterparty for the entire voucher (optional)',
  'Netto av linjene:': 'Net of lines:',
  'Differanse:': 'Difference:',
  'Bokfør sammensatt bilag': 'Post compound voucher',
  'Koble til eksisterende bilag': 'Link to existing voucher',
  'Velg ett eller flere uavstemte bilag som forklarer denne bankbevegelsen, også når datoen avviker fra bankens dato. Summen av bankbevegelsene på bilagene må stemme med banklinjen på øret.':
    'Select one or more unreconciled vouchers that explain this bank transaction, even when the date differs from the bank date. The sum of the bank amounts on the vouchers must match the bank line to the exact øre.',
  'Søk i uavstemte bilag': 'Search unreconciled vouchers',
  'Søk på bilagsnr, tekst, dato eller beløp …': 'Search by voucher no, text, date, or amount …',
  'Henter uavstemte bankbilag …': 'Loading unreconciled bank vouchers …',
  'Ingen uavstemte bankbilag i samme retning er tilgjengelige.':
    'No unreconciled bank vouchers in the same direction are available.',
  'Ingen bilag passer med søket.': 'No vouchers match the search.',
  'Samme beløp': 'Same amount',
  'Valgte bilag:': 'Selected vouchers:',
  'Koble bilag': 'Link voucher',
  'Koble bilaget': 'Link voucher',
  'Koble bilagene': 'Link vouchers',

  // --- /bank/ (dynamic script UI & validation strings) ---
  'Uten tekst fra banken': 'No description from bank',
  'Inn på konto (inntekt og innbetaling)': 'Into account (income and incoming payment)',
  'Ut fra konto (kostnad og trekk)': 'Out of account (expense and deduction)',
  'Hva var dette?': 'What was this?',
  'Før bilaget': 'Post voucher',
  'Før som nytt bilag': 'Post as new voucher',
  'Ført fra denne linjen som bilag': 'Posted from this line as voucher',
  'Fjern avstemmingen': 'Remove reconciliation',
  'Vi fikk ikke fjernet avstemmingen.': 'Could not remove the reconciliation.',
  'Vi fikk ikke avstemt linjen.': 'Could not reconcile the line.',
  Regelforslag: 'Rule suggestion',
  'Bokfør forslag': 'Post suggestion',
  'Vi fikk ikke bokført forslaget.': 'Could not post the suggestion.',
  'Vi fikk ikke bokført forslagene.': 'Could not post the suggestions.',
  'Vi fikk ikke ført bilaget.': 'Could not post the voucher.',
  'Vi fikk ikke ført innbetalingen.': 'Could not post the incoming payment.',
  'Vi fikk ikke ført betalingen.': 'Could not post the payment.',
  'Ingen ført betaling har samme beløp i nærheten av datoen.':
    'No posted payment has the same amount near this date.',
  '1 uavstemt linje har regelforslag klar til bekreftelse.':
    '1 unreconciled line has a rule suggestion ready for confirmation.',
  'Alt som er importert, er avstemt.': 'Everything imported has been reconciled.',
  'Ingen bevegelser å vise. Importer en kontoutskrift først.':
    'No transactions to display. Import a bank statement first.',
  'Vi fikk ikke hentet bevegelsene.': 'Could not load the transactions.',
  'Oppdater bankregel': 'Update bank rule',
  'Standard for kategorien': 'Default for category',
  'Ingen fast motpart': 'No fixed counterparty',
  'Alle standardreglene finnes allerede for dette selskapet.':
    'All default rules already exist for this company.',
  'Vi fikk ikke lagt til standardreglene.': 'Could not add default rules.',
  'Prioritet må være et heltall mellom 0 og 10 000.':
    'Priority must be an integer between 0 and 10,000.',
  'Vi fikk ikke lagret bankregelen.': 'Could not save the bank rule.',
  Pauset: 'Paused',
  Paus: 'Pause',
  'Vi fikk ikke endret bankregelen.': 'Could not update the bank rule.',
  'Vi fikk ikke slettet bankregelen.': 'Could not delete the bank rule.',
  'Vi fikk ikke hentet bankreglene.': 'Could not load bank rules.',
  'Ett eller flere beløp er høyere enn utestående på fakturaen.':
    'One or more amounts exceed the outstanding balance on the invoice.',
  'Ingen ubetalte kundefakturaer å fordele på.': 'No unpaid customer invoices to allocate to.',
  'Ingen åpne leverandørkreditnotaer å fordele på.':
    'No open supplier credit notes to allocate to.',
  'Ingen ubetalte leverandørfakturaer å fordele på.':
    'No unpaid supplier invoices to allocate to.',
  'Vi fikk ikke hentet åpne fakturaer.': 'Could not load open invoices.',
  'Fordelingen ble bokført som ett samlet betalingsbilag.':
    'The allocation was posted as a single combined payment voucher.',
  'Vi fikk ikke bokført fordelingen.': 'Could not post the allocation.',
  '0,00 kr (går opp)': 'NOK 0.00 (balanced)',
  'Brutto beløp (kr)': 'Gross amount (NOK)',
  'Valgfri linjetekst': 'Optional line description',
  'Linjetekst (valgfritt)': 'Line description (optional)',
  'Fjern linje': 'Remove line',
  'Sammensatt bilag': 'Compound voucher',
  'Skriv en beskrivelse for det sammensatte bilaget.':
    'Enter a description for the compound voucher.',
  'Hver linje må ha en gyldig kategori og et positivt beløp.':
    'Each line must have a valid category and a positive amount.',
  'Det sammensatte bilaget ble bokført og avstemt mot banklinjen.':
    'The compound voucher was posted and reconciled against the bank line.',
  'Vi fikk ikke bokført det sammensatte bilaget.': 'Could not post the compound voucher.',
  'Banklinjen ble avstemt mot bilaget.': 'The bank line was reconciled against the voucher.',
  'Vi fikk ikke hentet uavstemte bilag.': 'Could not load unreconciled vouchers.',
  'Vi fikk ikke koblet bilagene.': 'Could not link the vouchers.',
  'Fil klar for import': 'File ready for import',
  'Klikk eller dra en ny fil hit for å bytte': 'Click or drag a new file here to replace',
  'Velg filen du lastet ned fra nettbanken.': 'Choose the file you downloaded from online banking.',
  'Denne filen er importert fra før. Ingenting nytt ble lagret.':
    'This file has already been imported. Nothing new was saved.',
  'Vi fikk ikke importert filen.': 'Could not import the file.',
  'Vi fikk ikke hentet selskapet.': 'Could not load the company.',
  'Minst ett av bilagene er reversert, så bevegelsen er ikke forklart lenger.':
    'At least one of the vouchers has been reversed, so the transaction is no longer explained.',
  'Bilaget er reversert, så bevegelsen er ikke forklart lenger.':
    'The voucher has been reversed, so the transaction is no longer explained.',
  'Gi bankregelen et navn.': 'Give the bank rule a name.',
  'Fyll inn minst tekstfilter eller motpart, så regelen ikke treffer alle linjer.':
    'Enter at least a text filter or counterparty so the rule does not match every line.',
  'Velg hvilken kategori regelen skal foreslå.': 'Choose which category the rule should suggest.',
  'Kategorien går motsatt vei av retningen på regelen.':
    'The category direction is opposite to the rule direction.',
  'Minstebeløpet må være et gyldig tall (0 eller høyere).':
    'Minimum amount must be a valid number (0 or higher).',
  'Maksbeløpet må være et gyldig tall (0 eller høyere).':
    'Maximum amount must be a valid number (0 or higher).',
  'Minstebeløpet kan ikke være større enn maksbeløpet.':
    'Minimum amount cannot exceed maximum amount.',
  'Mulig leverandørfaktura': 'Possible supplier invoice',
  'Trolig leverandørfaktura': 'Likely supplier invoice',
  leverandør: 'supplier',
  'Bilag som allerede er ført fra denne regelen, blir ikke påvirket.':
    'Vouchers already posted from this rule will not be affected.',
  'Det føres et bilag på bankens dato og beløp, og linjen blir avstemt mot det.':
    'A voucher is posted with the bank date and amount, and the line is reconciled against it.',
  'Det føres et bilag på datoen og beløpet fra banken, og linjen blir avstemt mot det.':
    'A voucher is posted with the bank date and amount, and the line is reconciled against it.',
  'Hver linje føres som eget bilag på bankens dato og beløp, og avstemmes automatisk.':
    'Each line is posted as a separate voucher with the bank date and amount, and reconciled automatically.',

  // --- /betalinger/ (static markup & attributes) ---
  'Betalinger | Myntos': 'Payments | Myntos',
  'Betalinger og bankintegrasjon': 'Payments & bank integration',
  'Eksporter ISO 20022 pain.001-betalingsfiler til nettbanken, bokfør innbetalinger med KID fra Nets OCR Giro og camt.054, avstem hver bankkonto mot hovedboken og følg status for PSD2-bankkobling.':
    'Export ISO 20022 pain.001 remittance files to online banking, post incoming KID payments from Nets OCR Giro and camt.054, reconcile each bank account against the general ledger, and track PSD2 bank connection status.',
  'Eksporter ISO 20022 pain.001-betalingsfiler til nettbanken, bokfør innbetalinger med KID fra Nets OCR Giro og camt.054 og avstem hver bankkonto mot hovedboken.':
    'Export ISO 20022 pain.001 remittance files to online banking, post incoming KID payments from Nets OCR Giro and camt.054, and reconcile each bank account against the general ledger.',
  'Henter betalinger og bankstatus …': 'Loading payments and bank status …',
  'Seksjoner for betalinger': 'Payment sections',
  'Remittering (pain.001)': 'Remittance (pain.001)',
  'OCR og camt.054': 'OCR & camt.054',
  Kontoavstemming: 'Account reconciliation',
  'Opprett betalingsbunt': 'Create payment batch',
  'Samle åpne leverandørfakturaer, bokført lønn med forskuddstrekk eller manuelle skatte- og MVA-betalinger i en godkjent ISO 20022 pain.001.001.03-fil som kan lastes opp i nettbanken.':
    'Combine open supplier invoices, posted payroll with withholding tax, or manual tax and VAT payments into an approved ISO 20022 pain.001.001.03 file ready to upload to online banking.',
  'Selskapet har ingen registrert bankkonto ennå.':
    'The company has no registered bank account yet.',
  'Legg til kontonummer under Selskapet': 'Add an account number under Company',
  'før du oppretter en betalingsbunt.': 'before creating a payment batch.',
  'Betales fra bankkonto': 'Pay from bank account',
  'Utførelsesdato (forfall i bank)': 'Execution date (bank due date)',
  'F.eks. Leverandørbetaling mars': 'E.g. Supplier payments March',
  'Leverandørfakturaer (konto 2400)': 'Supplier invoices (account 2400)',
  'Ingen åpne leverandørfakturaer med gjenstående beløp akkurat nå.':
    'No open supplier invoices with an outstanding balance right now.',
  'Lønnskjøring (nettolønn og forskuddstrekk)': 'Payroll run (net pay and withholding tax)',
  'Bokført lønnskjøring (valgfritt)': 'Posted payroll run (optional)',
  'Ingen lønnskjøring valgt': 'No payroll run selected',
  'KID til Skatteetaten (valgfritt)': 'KID for Skatteetaten (optional)',
  'Oppgi KID fra A-melding hvis du har den': 'Enter KID from A-melding if available',
  'Ta med forskuddstrekk til Skatteetaten (7694.05.24802)':
    'Include withholding tax to Skatteetaten (7694.05.24802)',
  'Manuell betaling (skatt, MVA eller annet)': 'Manual payment (tax, VAT, or other)',
  'Annen betaling': 'Other payment',
  'F.eks. Skatteetaten': 'E.g. Skatteetaten',
  'Kontonummer eller IBAN': 'Account number or IBAN',
  'Kontonummer eller IBAN (valgfritt)': 'Account number or IBAN (optional)',
  '7694.05.24802 eller DE89370400440532013000': '7694.05.24802 or DE89370400440532013000',
  'BIC/SWIFT (valgfritt)': 'BIC/SWIFT (optional)',
  'F.eks. DNBANOKK eller COBADEFFXXX': 'E.g. DNBANOKK or COBADEFFXXX',
  'F.eks. COBADEFFXXX': 'E.g. COBADEFFXXX',
  'Oppgi kontonummer eller IBAN': 'Enter account number or IBAN',
  Mottakerland: 'Recipient country',
  'Konto / IBAN': 'Account / IBAN',
  'BIC / Land': 'BIC / Country',
  'IBAN-nummeret har ugyldig format eller kontrollsiffer (mod-97).':
    'The IBAN has an invalid format or check digit (mod-97).',
  'BIC/SWIFT-koden må være 8 eller 11 tegn (f.eks. DNBANOKK).':
    'The BIC/SWIFT code must be 8 or 11 characters (e.g. DNBANOKK).',
  'BIC/SWIFT-koden må være 8 eller 11 tegn (f.eks. COBADEFFXXX).':
    'The BIC/SWIFT code must be 8 or 11 characters (e.g. COBADEFFXXX).',
  'Beløp (kr)': 'Amount (NOK)',
  'Brukes i stedet for melding': 'Used instead of payment message',
  'F.eks. MVA 1. termin': 'E.g. VAT period 1',
  'Legg til manuell linje': 'Add manual line',
  'Krev to-personers godkjenning (anbefalt: en annen bruker må godkjenne før eksport)':
    'Require two-person approval (recommended: another user must approve before export)',
  Betalingsbunter: 'Payment batches',
  'Ingen betalingsbunter ennå. Opprett en bunt over, godkjenn den og last ned pain.001-filen til nettbanken.':
    'No payment batches yet. Create a batch above, approve it, and download the pain.001 file for online banking.',
  'KID-oppsett for mottakerkonto': 'KID setup for receiving account',
  'Veiledning for OCR/KID': 'OCR/KID setup guide',
  'Importer OCR eller camt.054': 'Import OCR or camt.054',
  'Betalingsfil fra banken (Nets OCR Giro eller ISO 20022 camt.054)':
    'Payment file from bank (Nets OCR Giro or ISO 20022 camt.054)',
  'Filen arkiveres og dedupliseres med SHA-256. Hver KID sjekkes mot åpne kundefakturaer (konto 1500), og ingenting bokføres før du trykker «Bokfør alle treff».':
    'The file is archived and deduplicated with SHA-256. Each KID is checked against open customer invoices (account 1500), and nothing is posted until you click "Post all matches".',
  'Importer fil': 'Import file',
  'Importerte KID-filer': 'Imported KID files',
  'Ingen importerte OCR- eller camt.054-filer ennå. Last opp en fil fra banken for å matche KID-innbetalinger automatisk.':
    'No imported OCR or camt.054 files yet. Upload a file from your bank to match KID payments automatically.',
  'Bankkonto mot hovedbok': 'Bank account vs. general ledger',
  'Sammenligner siste importerte camt.053-saldo på hver bankkonto mot tilhørende hovedbokskonto (standard 1920, eller f.eks. 1921, 1925 og 2390 driftskreditt).':
    'Compares the latest imported camt.053 balance on each bank account against its general ledger account (default 1920, or e.g. 1921, 1925, and 2390 overdraft facility).',
  Hovedbokskonto: 'GL account',
  Hovedboksaldo: 'GL balance',
  Banksaldo: 'Bank balance',
  Uavstemte: 'Unreconciled',
  Kobling: 'Mapping',
  'Ingen bankkontoer er registrert på dette selskapet ennå.':
    'No bank accounts are registered on this company yet.',
  'Legg til bankkonto under Selskapet': 'Add a bank account under Company',
  'Fordel ett bilag på flere banklinjer': 'Split one voucher across multiple bank lines',
  'Bruk dette når ett bokført bankbilag kom inn eller gikk ut som to eller flere separate banklinjer som summerer til bilagsbeløpet på øret.':
    'Use this when a single posted bank voucher arrived or was paid out as two or more separate bank lines summing to the voucher amount to the exact øre.',
  'Uavstemt bankbilag': 'Unreconciled bank voucher',
  'Avstem valgte linjer': 'Reconcile selected lines',
  'Automatisk bankkobling (Open Banking / PSD2)':
    'Automatic bank connection (Open Banking / PSD2)',
  'Myntos er klargjort for norske PSD2-leverandører (ZTL Payment, Aritma og Neonomics) med 90- og 180-dagers fornyelsespåminnelse. Når API-nøkler er lagt inn i miljøet, hentes transaksjoner direkte inn i bankavstemmingen.':
    'Myntos is ready for Norwegian PSD2 providers (ZTL Payment, Aritma, and Neonomics) with 90- and 180-day renewal reminders. Once API keys are configured in the environment, transactions are fetched directly into bank reconciliation.',
  'Nytt PSD2-samtykke': 'New PSD2 consent',
  'ZTL Payment': 'ZTL Payment',
  Aritma: 'Aritma',
  Neonomics: 'Neonomics',
  'Bankkonto (valgfritt)': 'Bank account (optional)',
  'Alle registrerte kontoer': 'All registered accounts',
  Gyldighetstid: 'Validity period',
  '180 dager (anbefalt PSD2 RTS)': '180 days (recommended PSD2 RTS)',
  'Start bankkobling': 'Start bank connection',
  'Registrerte samtykker': 'Registered consents',
  'Ingen aktive bankkoblinger ennå. I mellomtiden kan du importere':
    'No active bank connections yet. In the meantime, you can import',
  'camt.053-kontoutskrifter': 'camt.053 bank statements',
  'og OCR/camt.054-filer manuelt.': 'and OCR/camt.054 files manually.',

  // --- /betalinger/ (dynamic script UI, badges & validation strings) ---
  'KID / Melding': 'KID / Message',
  Betaler: 'Payer',
  'Matchet faktura': 'Matched invoice',
  'Fyll inn mottakers navn, kontonummer og beløp for å legge til linjen.':
    'Enter recipient name, account number, and amount to add the line.',
  'Beløpet må være et gyldig tall større enn null.':
    'Amount must be a valid number greater than zero.',
  'Kontonummeret har ugyldig mod-11 kontrollsiffer.':
    'The account number has an invalid mod-11 check digit.',
  'KID-nummeret har feil kontrollsiffer (MOD10/MOD11).':
    'The KID number has an invalid check digit (MOD10/MOD11).',
  'Velg utførelsesdato for betalingsbunten.': 'Choose an execution date for the payment batch.',
  'Oppretter betalingsbunt …': 'Creating payment batch …',
  'Fikk ikke opprettet betalingsbunten.': 'Could not create the payment batch.',
  'Godkjenn bunt': 'Approve batch',
  'Godkjenner …': 'Approving …',
  'Fikk ikke godkjent betalingsbunten.': 'Could not approve the payment batch.',
  'Last ned pain.001.xml': 'Download pain.001.xml',
  'Genererer XML …': 'Generating XML …',
  'Fikk ikke lastet ned pain.001-filen.': 'Could not download the pain.001 file.',
  'Last opp pain.002-status': 'Upload pain.002 status',
  'Leser pain.002 …': 'Reading pain.002 …',
  'Fikk ikke lest pain.002-filen.': 'Could not read the pain.002 file.',
  'Velg en Nets OCR Giro- eller camt.054-fil først.':
    'Choose a Nets OCR Giro or camt.054 file first.',
  'Importerer …': 'Importing …',
  'Denne filen er allerede importert tidligere (deduplisert med SHA-256).':
    'This file has already been imported previously (deduplicated with SHA-256).',
  'Fikk ikke importert filen.': 'Could not import the file.',
  'Fikk ikke bokført innbetalingene.': 'Could not post the incoming payments.',
  'Ingen åpne treff': 'No open matches',
  'Lagre kobling': 'Save mapping',
  'Fikk ikke lagret koblingen.': 'Could not save the mapping.',
  'Fikk ikke oppdatert kontoavstemmingen.': 'Could not refresh account reconciliation.',
  'Velg minst to banklinjer som summerer til bilagsbeløpet.':
    'Select at least two bank lines summing to the voucher amount.',
  'Avstemmer …': 'Reconciling …',
  'Fikk ikke fordelt bilaget på banklinjene.':
    'Could not split the voucher across the bank lines.',
  'Klar for kobling': 'Ready to connect',
  'Ikke aktivert ennå': 'Not enabled yet',
  'Starter samtykke …': 'Starting consent …',
  'Samtykke opprettet.': 'Consent created.',
  'Fikk ikke startet bankkobling.': 'Could not start bank connection.',
  'Ingen selskaper funnet på denne brukeren ennå.': 'No companies found for this user yet.',
  'Fikk ikke hentet betalingsoversikten.': 'Could not load the payments overview.',
  'Eksportert (pain.001)': 'Exported (pain.001)',
  'Sendt til bank': 'Sent to bank',
  'Delvis betalt': 'Partially paid',
  Akseptert: 'Accepted',
  Avvist: 'Rejected',
  'Treff på faktura': 'Invoice match',
  Overbetaling: 'Overpayment',
  'Allerede betalt': 'Already paid',
  'Ukjent KID': 'Unknown KID',
  Avvik: 'Variance',
  'Mangler kontoutskrift': 'Missing statement',
  'Venter på BankID': 'Awaiting BankID',
  'Utløper snart': 'Expiring soon',
  Utløpt: 'Expired',
  Tilbakekalt: 'Revoked',
  'Lønn og skattetrekk': 'Payroll & withholding tax',
  'Skatt og MVA': 'Tax & VAT',
  'Blandet bunt': 'Mixed batch',
  'Forskuddstrekk (Skatteetaten)': 'Withholding tax (Skatteetaten)',
  'Du har bare lesetilgang i dette selskapet.': 'You only have read-only access in this company.',
  'To-personers godkjenning krever at en annen kollega godkjenner bunten.':
    'Two-person approval requires another colleague to approve the batch.',

  // --- /bank/ & /betalinger/ PSD2 ZTL Payment V2 ---
  'Betalinger og PSD2': 'Payments & PSD2',
  'Hent direkte fra bank (PSD2)': 'Fetch directly from bank (PSD2)',
  'Synkroniser bokførte bevegelser fra tilkoblede kontoer uten å laste opp camt.053 manuelt. Samme bevegelse blir aldri importert to ganger.':
    'Sync booked transactions from connected accounts without manually uploading camt.053. The same transaction is never imported twice.',
  'Myntos henter bokførte kontoutskrifter automatisk fra tilkoblede kontoer (planlagt i bakgrunnen og når du åpner denne siden). Samme bevegelse blir aldri importert to ganger.':
    'Myntos fetches booked bank statements automatically from connected accounts (scheduled in the background and when you open this page). The same transaction is never imported twice.',
  'Oppdater saldo': 'Refresh balance',
  'Synkroniser fra bank (PSD2)': 'Sync from bank (PSD2)',
  'Vi fikk ikke hentet saldo fra banken.': 'Could not fetch balance from the bank.',
  'Vi fikk ikke synkronisert transaksjoner fra banken.':
    'Could not sync transactions from the bank.',
  Produksjon: 'Production',
  'Sandbox-testmiljø': 'Sandbox test environment',
  'Bedriftsverifisering (onboarding)': 'Company verification (onboarding)',
  'Før første bankkobling må selskapet godkjennes hos ZTL Payment med BankID (KYC/AML). Signatarer kan også gjenoppta uferdig verifisering herfra.':
    'Before your first bank connection, the company must be verified with ZTL Payment using BankID (KYC/AML). Signers can also resume unfinished verification here.',
  'Start bedriftsverifisering': 'Start company verification',
  'Gjenoppta verifisering': 'Resume verification',
  'Aktiver utenlandsbetalinger (FX)': 'Enable international payments (FX)',
  'Avbryt verifisering': 'Cancel verification',
  'Test-org.nr. (kun sandbox, valgfritt)': 'Test org. no. (sandbox only, optional)',
  'Bruk selskapets org.nr. eller 111111111 / 222222222 / 333333333':
    'Use company org. no. or 111111111 / 222222222 / 333333333',
  'Banksamtykke (BankID)': 'Bank consent (BankID)',
  'Gi Myntos samtykke i banken med BankID for å hente kontoer, sanntidssaldo, transaksjoner og sende betalinger. Samtykket gjelder i 90 eller 180 dager.':
    'Grant Myntos consent in your bank with BankID to fetch accounts, real-time balances, transactions, and initiate payments. Consent lasts 90 or 180 days.',
  Bankgren: 'Bank branch',
  'Bruker-ID i banken': 'Bank user ID',
  Kontotype: 'Account type',
  'Bedriftskonto (BUSINESS)': 'Business account (BUSINESS)',
  'Privatkonto for ENK (PRIVATE)': 'Personal account for sole prop (PRIVATE)',
  'Knytt til registrert bankkonto (valgfritt)': 'Link to registered bank account (optional)',
  'Skann QR-koden med bankappen for å fullføre godkjenning:':
    'Scan the QR code with your banking app to complete authentication:',
  'Tilkoblede bankkontoer og transaksjonssynk': 'Connected bank accounts & transaction sync',
  'Hent kontoer fra bank': 'Fetch accounts from bank',
  'Synkroniser fra dato (valgfritt)': 'Sync from date (optional)',
  'Synkroniser til dato (valgfritt)': 'Sync to date (optional)',
  'Synkroniser transaksjoner': 'Sync transactions',
  'Direkte PSD2-betalinger': 'Direct PSD2 payments',
  'Innland og kurv': 'Domestic & basket',
  'Utland og valuta': 'International & FX',
  'Fra betalingsbunt': 'From payment batch',
  'Betal fra tilkoblet konto': 'Pay from connected account',
  'Legg i betalingskurv': 'Add to payment basket',
  'Opprett utenlandsbetaling': 'Create international payment',
  'Opprett lønnsutbetaling': 'Create payroll payment',
  'Send bunt til banken': 'Send batch to bank',
  'Godkjenn valgte med BankID': 'Approve selected with BankID',
  '2. godkjenning (BankID)': '2nd approval (BankID)',
  'Hent ny kurs': 'Refresh FX quote',
  'Kanseller betaling': 'Cancel payment',
  'Tilbakekall samtykke': 'Revoke consent',
  'Ingen direkte PSD2-betalinger opprettet ennå.': 'No direct PSD2 payments created yet.',
  'Ikke startet': 'Not started',
  'Manuell gjennomgang': 'Manual review',
  'Til manuell gjennomgang': 'Pending manual review',
  'Avvist / avbrutt': 'Rejected / cancelled',
  'Klar for godkjenning': 'Ready for approval',
  'Klar for BankID-godkjenning': 'Ready for BankID approval',
  'Venter på 2. godkjenner': 'Awaiting 2nd approver',
  'Godkjent (BankID)': 'Approved (BankID)',
  'Planlagt i bank': 'Scheduled in bank',
  'Under behandling i bank': 'Processing in bank',
  'Under behandling': 'Processing',
  'Feilet ved opprettelse': 'Failed on creation',
  Utført: 'Completed',
  Kansellert: 'Cancelled',
  Innenlandsbetaling: 'Domestic payment',
  Innlandsbetaling: 'Domestic payment',
  'Utland / valuta': 'International / FX',
  'Utenlandsbetaling (FX)': 'International payment (FX)',
  Lønnsutbetaling: 'Payroll payment',
  'Manglende dekning på konto': 'Insufficient funds on account',
  'Kansellert av bruker eller i nettbank': 'Cancelled by user or in online banking',
  'Valutakurs utløpt før godkjenning': 'FX quote expired before approval',
  'Avvist av banken': 'Rejected by the bank',
  'Valutakursavtale bekreftet': 'FX rate agreement confirmed',
  'Koble selskapets bankkontoer direkte via ZTL Payment for sanntidssaldo, automatisk transaksjonssynkronisering til bankavstemming og direkte betalinger med BankID.':
    'Connect the company bank accounts directly via ZTL Payment for real-time balances, automatic transaction sync into bank reconciliation, and direct payments with BankID.',
  'Selskapsgodkjenning hos ZTL': 'Company onboarding with ZTL',
  'Før første bankkobling må selskapet godkjennes og signere kundeavtale hos ZTL. Gjenopptar du en påbegynt godkjenning, hentes en ny lenke fra der du stoppet.':
    'Before your first bank connection, the company must be verified and sign a customer agreement with ZTL. Resuming an unfinished onboarding fetches a fresh link from where you left off.',
  'Sandbox-testvalg (kun i testmiljø)': 'Sandbox test options (test environment only)',
  'Bruk reserverte testnumre for forutsigbart utfall (111111111 = Accepted, 222222222 = ManualHandling, 333333333 = Rejected) eller et gyldig Tenor-organisasjonsnummer.':
    'Use reserved test numbers for a deterministic outcome (111111111 = Accepted, 222222222 = ManualHandling, 333333333 = Rejected) or a valid Tenor organization number.',
  'Test-land': 'Test country',
  'Danmark (DK)': 'Denmark (DK)',
  'Sverige (SE)': 'Sweden (SE)',
  'Overstyr organisasjonsnummer i sandbox (valgfritt)':
    'Override organization number in sandbox (optional)',
  'F.eks. 111111111 eller Tenor-orgnr': 'E.g. 111111111 or Tenor org. no.',
  'Start selskapsgodkjenning': 'Start company onboarding',
  'Åpne ZTL-signering': 'Open ZTL signing',
  'Avbryt onboarding': 'Cancel onboarding',
  'Aktiver utenlandsbetalinger': 'Enable international payments',
  'Samtykket er personlig, gjelder per bank og organisasjonsnummer, og varer normalt i 180 dager. Når samtykket er gyldig, hentes autoriserte kontoer automatisk.':
    'Consent is personal, applies per bank and organization number, and normally lasts 180 days. Once valid, authorized accounts are fetched automatically.',
  Bankland: 'Bank country',
  'Henter støttede banker …': 'Loading supported banks …',
  'F.eks. TX99999 (DNB sandbox) eller fødselsnummer':
    'E.g. TX99999 (DNB sandbox) or national ID number',
  'Hent sanntidssaldo (bokført og disponibel) og synkroniser bokførte bevegelser rett inn i':
    'Fetch real-time balances (booked and available) and sync booked transactions straight into',
  'uten duplikater.': 'without duplicates.',
  'Ingen tilkoblede kontoer funnet ennå. Fullfør banksamtykke over og trykk «Oppdater status» på samtykket for å hente kontoene.':
    'No connected accounts found yet. Complete bank consent above and click "Refresh status" on the consent to fetch accounts.',
  'Direkte bankbetaling (PSD2)': 'Direct bank payment (PSD2)',
  'Opprett innenlandsbetalinger, betalingskurver, utenlandsbetalinger med valutakurs eller lønnsutbetalinger direkte mot banken. Opprettelse og BankID-godkjenning er to separate steg, slik at avbrutt signering eller to-personers godkjenning alltid kan gjenopptas her.':
    'Create domestic payments, payment baskets, cross-border FX payments, or payroll directly with your bank. Creation and BankID approval are separate steps so interrupted signing or four-eyes approval can always be resumed here.',
  'Betal fra tilkoblet bankkonto': 'Pay from connected bank account',
  'Ingen aktiv konto ennå': 'No active account yet',
  'Betalingstype for PSD2': 'PSD2 payment type',
  'Innenlands / kurv': 'Domestic / basket',
  'Send godkjent bunt': 'Send approved batch',
  'F.eks. Leverandør AS': 'E.g. Supplier Ltd',
  'Kontonummer (11 sifre eller IBAN)': 'Account number (11 digits or IBAN)',
  'Legg til i kurv': 'Add to basket',
  'Opprett betaling i bank': 'Create payment in bank',
  'Internasjonal betalingstjeneste er stengt fredag kl. 23:00 til mandag kl. 08:00. SPOT-betalinger etter fredag kl. 16:00 utføres mandag. Ved valutaveksling inngås bindende valutakursavtale med tidsbegrenset kurs og kanselleringsgebyr ved avbrudd.':
    'International payments are closed from Friday 23:00 to Monday 08:00. SPOT payments after Friday 16:00 execute on Monday. Currency conversion enters a binding FX contract with a time-limited quote and cancellation fee on break.',
  'F.eks. Example GmbH': 'E.g. Example GmbH',
  'Mottakerland (ISO-2)': 'Recipient country (ISO-2)',
  'Tyskland (DE)': 'Germany (DE)',
  'Storbritannia (GB)': 'United Kingdom (GB)',
  'USA (US)': 'United States (US)',
  'IBAN eller kontonummer': 'IBAN or account number',
  DE89370400440532013000: 'DE89370400440532013000',
  'BIC/SWIFT': 'BIC/SWIFT',
  COBADEFFXXX: 'COBADEFFXXX',
  'Beløp i mottakervaluta': 'Amount in recipient currency',
  'Forfallsdato (SPOT eller termin FWD)': 'Due date (SPOT or forward FWD)',
  'Melding til mottaker': 'Message to recipient',
  'Invoice 2026-88': 'Invoice 2026-88',
  'Mottakers gateadresse': 'Recipient street address',
  Hauptstrasse: 'Hauptstrasse',
  'Postnummer og by': 'Postal code and city',
  '10115 Berlin': '10115 Berlin',
  'Hent kurs og opprett utenlandsbetaling': 'Get FX quote & create international payment',
  'Lønn med utbetaling i dag må opprettes før kl. 11:00 (krediteres ca. kl. 15:30). Lønn opprettet før kl. 23:59 med forfall i morgen krediteres normalt kl. 09:30–10:00. Norske og utenlandske lønnsutbetalinger splittes automatisk i to separate BankID-signeringer.':
    'Same-day payroll must be created before 11:00 (credited around 15:30). Payroll created before 23:59 for tomorrow is normally credited between 09:30 and 10:00. Norwegian and international salaries are split automatically into two separate BankID approvals.',
  'Ansatt navn': 'Employee name',
  'Kontonummer / IBAN': 'Account number / IBAN',
  'Velg godkjent betalingsbunt': 'Select approved payment batch',
  'Ingen godkjente betalingsbunter': 'No approved payment batches',
  'Send betalingsbunt til bank (PSD2)': 'Send payment batch to bank (PSD2)',
  'Opprettede PSD2-betalinger': 'Created PSD2 payments',
  'Jeg bekrefter at jeg inngår en bindende valutakursavtale og er kjent med at kansellering kan medføre kanselleringsgebyr.':
    'I confirm that I am entering a binding FX rate agreement and understand that cancellation may incur a cancellation fee.',
  'Godkjenn valgte i bank (BankID)': 'Approve selected in bank (BankID)',
  'Hvis selskapet ikke lenger skal bruke automatisk bankkobling (PSD2), kan du avslutte ZTL-abonnementet her for å stoppe løpende kostnader og tilbakekalle lokale banksamtykker.':
    'If the company will no longer use automatic bank connection (PSD2), you can cancel the ZTL subscription here to stop ongoing charges and revoke local bank consents.',
  'Avslutt ZTL-abonnement': 'Cancel ZTL subscription',
  'Avslutning stopper ZTL-abonnementet for dette selskapet og tilbakekaller alle aktive PSD2-banksamtykker lokalt. Du kan starte på nytt senere ved behov.':
    'Cancelling stops the ZTL subscription for this company and revokes all active PSD2 bank consents locally. You can start again later if needed.',
  'Bekreft avslutning': 'Confirm cancellation',
  'Avslutter …': 'Cancelling …',
  'ZTL-abonnementet er avsluttet for selskapet.':
    'The ZTL subscription has been cancelled for this company.',
  'Fikk ikke avsluttet ZTL-abonnementet.': 'Could not cancel the ZTL subscription.',
  'Automatisk synk': 'Auto-sync',
  'Henter bokførte transaksjoner automatisk to ganger i døgnet (kl. 00:15 og 12:15).':
    'Fetches booked transactions automatically twice a day (00:15 and 12:15 Oslo time).',
  'Automatisk synkronisering er skrudd på.': 'Automatic syncing is turned on.',
  'Automatisk synkronisering er satt på pause.': 'Automatic syncing is paused.',
  'Fikk ikke oppdatert innstillingen for automatisk synkronisering.':
    'Could not update the automatic syncing setting.',
  'Synkroniserer alle …': 'Syncing all …',
  'Ingen aktive tilkoblede bankkontoer var klare for synkronisering.':
    'No active connected bank accounts were ready to sync.',
  'Fikk ikke synkronisert alle bankkontoene.': 'Could not sync all bank accounts.',
  'Registrer i selskapet': 'Register in company',
  'Registrerer …': 'Registering …',
  'Fikk ikke registrert bankkontoen i selskapet.':
    'Could not register the bank account in the company.',
  'Last ned betalingsbevis (PDF)': 'Download payment proof (PDF)',
  'Laster ned PDF …': 'Downloading PDF …',
  'Betalingsbevis (PDF) lastet ned.': 'Payment proof (PDF) downloaded.',
  'Fikk ikke lastet ned betalingsbeviset (PDF).': 'Could not download the payment proof (PDF).',
  'Arkiver i dokumentarkiv': 'Archive in document archive',
  'Arkiverer …': 'Archiving …',
  'Fikk ikke arkivert betalingsbeviset i dokumentarkivet.':
    'Could not archive the payment proof in the document archive.',

  // --- /budsjett/ (static markup & attributes) ---
  Budsjettår: 'Budget year',
  Budsjettype: 'Budget type',
  'Resultat (3000–8299)': 'Income statement (3000–8299)',
  'Balanse (1000–2999)': 'Balance sheet (1000–2999)',
  'Likviditet (1000–8299)': 'Cash flow (1000–8299)',
  Scenario: 'Scenario',
  '+ Nytt scenario': '+ New scenario',
  'Avdeling / prosjekt': 'Department / project',
  'Hele selskapet': 'Entire company',
  'Sett opp resultat-, balanse- eller likviditetsbudsjett for ett eller flere scenarier, eventuelt avgrenset til avdeling eller prosjekt, og følg avviket mot bokført regnskap fortløpende.':
    'Set up an income statement, balance sheet, or cash flow budget for one or more scenarios, optionally scoped to a department or project, and track variance against actuals continuously.',
  'Henter budsjettet …': 'Loading budget …',
  'Navn på budsjettet': 'Budget name',
  'Budsjett 2026': 'Budget 2026',
  'Forutsetninger, prisjustering eller planlagte investeringer':
    'Assumptions, price adjustments, or planned investments',
  'Justering (%)': 'Adjustment (%)',
  'Justering i prosent': 'Percentage adjustment',
  'Kopier fra fjoråret (± %)': 'Copy from prior year (± %)',
  'Slett budsjett': 'Delete budget',
  'Lagrede budsjetter:': 'Saved budgets:',
  Scenariosammenligning: 'Scenario comparison',
  'Sammenlign alle lagrede scenarier for valgt år mot bokført regnskap.':
    'Compare all saved scenarios for the selected year against posted actuals.',
  'Budsjett innt./tilg.': 'Budget rev./inflow',
  'Budsjett kost./avg.': 'Budget exp./outflow',
  'Budsjett netto': 'Budget net',
  'Avvik hittil (netto)': 'YTD variance (net)',
  'Budsjett mot regnskap': 'Budget vs. actuals',
  'Hittil i år t.o.m.': 'Year-to-date through',
  'Avvik per kontogruppe og konto': 'Variance by account group and account',
  'Positivt avvik på inntekter og resultat er gunstig. Positivt avvik på kostnader betyr høyere kostnad enn budsjettert. Skatt og årsavslutning (konto 8300-8999) holdes utenfor.':
    'Positive variance on revenue and net income is favourable. Positive variance on expenses means higher cost than budgeted. Tax and year-end closing (accounts 8300–8999) are excluded.',
  'Kontogruppe / konto': 'Account group / account',
  'Budsjett (hittil)': 'Budget (YTD)',
  'Regnskap (hittil)': 'Actuals (YTD)',
  'Avvik (kr)': 'Variance (NOK)',
  'Avvik (%)': 'Variance (%)',
  'Budsjett (år)': 'Budget (year)',
  'Regnskap (år)': 'Actuals (year)',
  Budsjettlinjer: 'Budget lines',
  'Fyll inn årsbeløp for lik fordeling på 12 måneder (med eventuelle restører i desember), eller rediger enkeltmåneder direkte. Både inntekter og kostnader oppgis som positive tall.':
    'Enter an annual amount to split evenly across 12 months (with any rounding remainder in December), or edit individual months directly. Enter both revenue and expenses as positive numbers.',
  'Eller kontogruppe': 'Or account group',
  'Legg til gruppe': 'Add group',
  'Ingen budsjettlinjer for dette året ennå. Legg til en konto over eller klikk «Kopier fra fjoråret (± %)».':
    'No budget lines for this year yet. Add an account above or click "Copy from prior year (± %)".',
  Årsbeløp: 'Annual amount',
  Jan: 'Jan',
  Feb: 'Feb',
  Mar: 'Mar',
  Apr: 'Apr',
  Jun: 'Jun',
  Jul: 'Jul',
  Aug: 'Aug',
  Sep: 'Sep',
  Okt: 'Oct',
  Nov: 'Nov',
  Des: 'Dec',
  'Lagre budsjett': 'Save budget',

  // --- /budsjett/ (dynamic script UI) ---
  Hovedbudsjett: 'Main budget',
  Likviditet: 'Cash flow',
  'Eiendeler (1000–1999)': 'Assets (1000–1999)',
  'Egenkapital og gjeld (2000–2999)': 'Equity & liabilities (2000–2999)',
  'Sum egenkapital og gjeld': 'Total equity & liabilities',
  'Differanse (eiendeler − EK/gjeld)': 'Difference (assets − equity/liabilities)',
  'Utgående 31.12': 'Closing 31 Dec',
  'Innbetalinger og finansieringstilgang': 'Inflows & financing inflows',
  'Utbetalinger og kapitalbinding': 'Outflows & capital commitments',
  'Sum innbetalinger / tilgang': 'Total inflows',
  'Sum utbetalinger / binding': 'Total outflows',
  'Netto likviditetsendring': 'Net cash change',
  'Sum inntekter': 'Total revenue',
  'Sum kostnader': 'Total expenses',
  Januar: 'January',
  Februar: 'February',
  Mars: 'March',
  April: 'April',
  Juni: 'June',
  Juli: 'July',
  August: 'August',
  September: 'September',
  Oktober: 'October',
  November: 'November',
  Desember: 'December',
  'Vi fikk ikke hentet budsjettet.': 'Could not load the budget.',
  'Navn på nytt scenario (for eksempel Optimistisk, Konservativt eller Prognose Q3):':
    'Name of new scenario (e.g. Optimistic, Conservative, or Q3 Forecast):',
  'Scenarionavn må være 1–64 tegn og kan ikke inneholde «:».':
    'Scenario name must be 1–64 characters and cannot contain ":".',
  'Vi fikk ikke hentet avvikstallene.': 'Could not load variance figures.',
  'Justering i prosent må være et tall, for eksempel 5 eller -10.':
    'Percentage adjustment must be a number, e.g. 5 or -10.',
  'Vi fikk ikke kopiert fra fjoråret.': 'Could not copy from prior year.',
  'Vi fikk ikke lagret budsjettet.': 'Could not save the budget.',
  'Vi fikk ikke slettet budsjettet.': 'Could not delete the budget.',
  'Vi fikk ikke lastet budsjettsiden.': 'Could not load the budget page.',
  måneden: 'the month',

  // --- /firmakort/ (static markup & attributes) ---
  'Firmakort og kortavstemming | Myntos': 'Corporate cards & reconciliation | Myntos',
  'Firmakort og kortavstemming': 'Corporate cards & reconciliation',
  'Hold oversikt over bedriftens kreditt- og utleggskort, importer kortutskrifter som CSV med automatisk duplikatsjekk, følg opp manglende kvitteringer per kortholder og bokfør kjøp og månedlig kortoppgjør (konto':
    "Keep track of the company's credit and expense cards, import card statements as CSV with automatic duplicate detection, follow up on missing receipts per cardholder, and post purchases and monthly card settlements (account",
  ') i journal': ') in journal',
  'Henter firmakort og korttransaksjoner …': 'Loading corporate cards and card transactions …',
  'Oversikt og kvitteringskontroll': 'Overview & receipt control',
  'Status per kortholder': 'Status by cardholder',
  Kort: 'Card',
  Kortholder: 'Cardholder',
  Gjeldskonto: 'Liability account',
  'Mangler kvittering': 'Missing receipt',
  'Kortgjeld (hovedbok)': 'Card liability (GL)',
  Firmakortregister: 'Corporate card register',
  '+ Registrer firmakort': '+ Register corporate card',
  'Du har lesetilgang til dette regnskapet. Medlemmer med skrivetilgang kan registrere kort, importere CSV-utskrifter, matche, bokføre og gjøre opp firmakort.':
    'You have read-only access to these books. Members with write access can register cards, import CSV statements, match, post, and settle corporate cards.',
  'Nytt firmakort': 'New corporate card',
  'Lagre bare de siste fire sifrene for gjenkjenning – aldri fullt kortnummer eller CVC. Standard gjeldskonto':
    'Store only the last four digits for identification – never the full card number or CVC. Default liability account',
  'opprettes automatisk ved behov.': 'is created automatically if needed.',
  Kortnavn: 'Card name',
  'For eksempel Eurocard Daglig leder': 'E.g. Eurocard Managing Director',
  'Siste 4 siffer': 'Last 4 digits',
  Utsteder: 'Issuer',
  Eurocard: 'Eurocard',
  Mastercard: 'Mastercard',
  Visa: 'Visa',
  Pleo: 'Pleo',
  Mynt: 'Mynt',
  'Annet firmakort': 'Other corporate card',
  'Navn på ansatt eller leder': 'Name of employee or manager',
  'Koblet ansatt (valgfritt)': 'Linked employee (optional)',
  'Gjeldskonto (NS 4102)': 'Liability account (NS 4102)',
  'Lagre firmakort': 'Save corporate card',
  'Ingen firmakort registrert ennå. Klikk «+ Registrer firmakort» for å legge til bedriftens første kort.':
    'No corporate cards registered yet. Click "+ Register corporate card" to add the company\'s first card.',
  'Importer kortutskrift (CSV)': 'Import card statement (CSV)',
  'Gjenkjenner automatisk Eurocard, Mastercard, Visa, Pleo, Mynt og norske kortutskrifter (UTF-8 og Windows-1252, semikolon og komma). Duplikatlinjer hoppes over automatisk.':
    'Automatically recognises Eurocard, Mastercard, Visa, Pleo, Mynt, and Norwegian card statements (UTF-8 and Windows-1252, semicolon and comma). Duplicate rows are skipped automatically.',
  'Velg firmakort': 'Select corporate card',
  'Velg eller slipp CSV-fil': 'Choose or drop CSV file',
  'Slipp CSV-fil her eller klikk for å velge fil': 'Drop CSV file here or click to choose a file',
  'Maks 5 MB. Støtter beløp i NOK og originalvaluta.':
    'Max 5 MB. Supports amounts in NOK and original currency.',
  'Inverter fortegn (bruk hvis banken eksporterer kortkjøp som negative tall)':
    'Invert sign (use if the bank exports card purchases as negative numbers)',
  'Importer transaksjoner': 'Import transactions',
  'Månedlig kortoppgjør (2385 mot 1920)': 'Monthly card settlement (2385 against 1920)',
  'Når månedens kortfaktura betales fra driftskonto, fører du oppgjøret her: Debet':
    'When the monthly card invoice is paid from the operating bank account, post the settlement here: Debit',
  '/ Kredit': '/ Credit',
  '(mva-fritt).': '(no VAT).',
  'Kortfaktura mars 2026': 'Card invoice March 2026',
  'Bokfør kortoppgjør': 'Post card settlement',
  Korttransaksjoner: 'Card transactions',
  'Alle kort': 'All cards',
  'Vis bare manglende kvittering': 'Show missing receipts only',
  Uavstemt: 'Unreconciled',
  Matchet: 'Matched',
  Ignorert: 'Ignored',
  'Ingen korttransaksjoner funnet for valgt filter.':
    'No card transactions found for the selected filter.',

  // --- /firmakort/ (dynamic script UI & VAT options) ---
  'Uavstemte transaksjoner': 'Unreconciled transactions',
  'Bokførte / matchede': 'Posted / matched',
  'Samlet kortgjeld (hovedbok)': 'Total card liability (GL)',
  'Konto 2385': 'Account 2385',
  Aktivt: 'Active',
  Deaktivert: 'Disabled',
  'Totalt linjer': 'Total lines',
  'Vis transaksjoner': 'View transactions',
  'Kunne ikke oppdatere kortet.': 'Could not update the card.',
  'Kunne ikke slette kortet.': 'Could not delete the card.',
  'Datakostnad og programvare': 'IT & software expenses',
  'Telefon og internett': 'Phone & internet',
  'Drivstoff og bilkostnad': 'Fuel & vehicle expenses',
  'Reklame og markedsføring': 'Advertising & marketing',
  'Annen driftskostnad': 'Other operating expenses',
  'Kvittering er mottatt og kontrollert': 'Receipt received and verified',
  'Kunne ikke bokføre korttransaksjonen.': 'Could not post the card transaction.',
  'Kostnads-/eiendelskonto': 'Expense / asset account',
  Bokføringsdato: 'Posting date',
  Bilagstekst: 'Voucher description',
  'Bilags-ID fra bilagsregisteret': 'Voucher ID from voucher register',
  'Marker kvittering som mottatt': 'Mark receipt as received',
  'Match mot bilag': 'Match to voucher',
  'Oppgi en gyldig bilags-ID.': 'Enter a valid voucher ID.',
  'Korttransaksjonen er matchet mot eksisterende bilag.':
    'The card transaction has been matched to an existing voucher.',
  'Kunne ikke matche mot bilaget.': 'Could not match to the voucher.',
  'Begrunnelse for reversering (minst 10 tegn, bokføringsforskriften § 5-12)':
    'Reason for reversal (at least 10 characters, Bookkeeping Regulation § 5-12)',
  'Bekreft reversering': 'Confirm reversal',
  'Begrunnelsen må være minst 10 tegn.': 'The reason must be at least 10 characters.',
  'Kunne ikke reversere bilaget.': 'Could not reverse the voucher.',
  'Begrunnelse for reversering': 'Reason for reversal',
  'Match bilag': 'Match voucher',
  Ignorer: 'Ignore',
  'Kunne ikke ignorere.': 'Could not ignore.',
  Avkoble: 'Unmatch',
  'Kunne ikke avkoble.': 'Could not unmatch.',
  Gjenåpne: 'Reopen',
  'Kunne ikke gjenåpne.': 'Could not reopen.',
  'Marker kvittering mottatt': 'Mark receipt received',
  'Marker mangler kvittering': 'Mark receipt missing',
  'Kunne ikke oppdatere kvitteringsstatus.': 'Could not update receipt status.',
  'Fyll ut både kortnavn og kortholder.': 'Fill in both card name and cardholder.',
  'Oppgi nøyaktig 4 siffer for siste fire siffer på kortet.':
    'Enter exactly 4 digits for the last four digits of the card.',
  'Kunne ikke lagre firmakortet.': 'Could not save the corporate card.',
  'Velg et firmakort først.': 'Select a corporate card first.',
  'Velg eller slipp en CSV-fil først.': 'Choose or drop a CSV file first.',
  'Kunne ikke importere CSV-filen.': 'Could not import the CSV file.',
  'Oppgi firmakort, oppgjørsdato og et gyldig beløp over 0 kr.':
    'Enter corporate card, settlement date, and a valid amount greater than NOK 0.',
  'Kunne ikke bokføre kortoppgjøret.': 'Could not post the card settlement.',
  'Opprett et selskap før du bruker firmakort og kortavstemming.':
    'Create a company before using corporate cards and reconciliation.',
  'Kunne ikke hente firmakort og transaksjoner.':
    'Could not load corporate cards and transactions.',
  '0 - Ingen mva (bompenger, mat, utland uten omvendt avgift)':
    '0 - No VAT (tolls, meals, foreign without reverse charge)',
  '1 - Inngående mva 25 % (ordinære kjøp i Norge)':
    '1 - Input VAT 25% (standard purchases in Norway)',
  '13 - Inngående mva 12 % (hotell, persontransport)':
    '13 - Input VAT 12% (hotels, passenger transport)',
  '11 - Inngående mva 15 % (næringsmidler)': '11 - Input VAT 15% (foodstuffs)',
  '86 - Tjenester fra utlandet 25 %, med fradragsrett (SaaS m.m.)':
    '86 - Imported services 25%, deductible (SaaS etc.)',
  '87 - Tjenester fra utlandet 25 %, uten fradragsrett':
    '87 - Imported services 25%, non-deductible',
  '88 - Tjenester fra utlandet 12 %, med fradragsrett':
    '88 - Imported services 12%, deductible',

  // --- /laan/ (static markup & attributes) ---
  'Registrer både fleksible lån (som gjeld til eier) og bedriftslån med nedbetalingsplan i':
    'Register both flexible loans (such as owner loans) and business loans with an amortisation schedule in',
  'Registrer bedriftslån med nedbetalingsplan i':
    'Register business loans with an amortisation schedule in',
  ', og bokfør utbytteavsetning og utbetaling for AS.':
    ', and post dividend provisions and payouts for AS companies.',
  'Støttede lånetyper og utbytteposteringer': 'Supported loan types & dividend entries',
  'Støtter fleksible lån uten fast nedbetalingsplan (med utvidelse av gjeld, sporadiske nedbetalinger og valgfrie renter/gebyrer), samt annuitetslån, serielån og avdragsfrie lån med automatisk plan. For aksjeselskap kan du også føre avsetning til utbytte (':
    'Supports flexible loans without a fixed amortisation schedule (with loan expansions, sporadic repayments, and optional interest/fees), as well as annuity, serial, and interest-only loans with automatic schedules. For limited companies (AS), you can also post dividend provisions (',
  'Støtter annuitetslån, serielån og avdragsfrie lån med automatisk fordeling av avdrag, renter og termingebyr. For aksjeselskap kan du også føre avsetning til utbytte (':
    'Supports annuity, serial, and interest-only loans with automatic allocation of principal, interest, and instalment fees. For limited companies (AS), you can also post dividend provisions (',
  ') og utbetaling (': ') and payouts (',
  ') med full reverseringsstøtte.': ') with full reversal support.',
  'Henter lån og utbytte …': 'Loading loans and dividends …',
  'Velg seksjon': 'Select section',
  'Lån og nedbetaling': 'Loans & repayment',
  'Utbytte (AS)': 'Dividends (AS)',
  'Registrerte lån': 'Registered loans',
  '+ Registrer nytt lån': '+ Register new loan',
  'Ingen lån registrert ennå.': 'No loans registered yet.',
  'Registrer nytt lån': 'Register new loan',
  'Du har lesetilgang til dette regnskapet. Medlemmer med skrivetilgang kan registrere lån og bokføre utbetalinger og terminer.':
    'You have read-only access to these books. Members with write access can register loans and post drawdowns and instalments.',
  'Navn på lån': 'Loan name',
  'For eksempel Driftslån bank eller Aksjonærlån 2026':
    'E.g. Operating bank loan or Shareholder loan 2026',
  Långiver: 'Lender',
  'For eksempel DNB, SpareBank 1 eller eier': 'E.g. DNB, SpareBank 1, or owner',
  Lånetype: 'Loan type',
  Banklån: 'Bank loan',
  Aksjonærlån: 'Shareholder loan',
  'Annet lån': 'Other loan',
  'Standardkonto (2220, 2240, 2255, 2290, 2380 eller 2915) opprettes automatisk ved behov.':
    'Default accounts (2220, 2240, 2255, 2290, 2380, or 2915) are created automatically if needed.',
  'Standardkonto (2220, 2240, 2255, 2290 eller 2380) opprettes automatisk ved behov.':
    'Default accounts (2220, 2240, 2255, 2290, or 2380) are created automatically if needed.',
  Rentekonto: 'Interest account',
  'Standard 8150, eller velg 8159 (Annen rentekostnad), 8130 (konsern) eller egen 81xx-konto.':
    'Default 8150, or choose 8159 (Other interest expense), 8130 (group company), or a custom 81xx account.',
  Nedbetalingstype: 'Repayment type',
  'Annuitetslån (fast terminbeløp)': 'Annuity loan (fixed instalment)',
  'Serielån (fast avdrag)': 'Serial loan (fixed principal)',
  'Avdragsfritt (kun renter til forfall)': 'Interest-only (interest until maturity)',
  'Fleksibelt lån (ingen nedbetalingsplan)': 'Flexible loan (no amortisation schedule)',
  'Hovedstol (kr)': 'Principal (NOK)',
  'Startbeløp / hovedstol (kr)': 'Initial balance / principal (NOK)',
  'Kan settes til 0,00 kr hvis du vil føre innbetalinger med «Utvid lån» etterpå.':
    'Can be set to 0.00 NOK if you want to post additions using "Expand loan" afterwards.',
  'Nominell årsrente (%)': 'Nominal annual interest rate (%)',
  'Løpetid (måneder)': 'Term (months)',
  'Termingebyr (kr per mnd)': 'Instalment fee (NOK per month)',
  'Første forfallsdato': 'First due date',
  'Ingen motpart valgt': 'No counterparty selected',
  'Notat / lånenummer (valgfritt)': 'Note / loan number (optional)',
  'Avtalenummer, sikkerhet eller betingelser': 'Agreement number, collateral, or terms',
  'Registreringen lager ingen bilag ennå. Etter opprettelse kan du bokføre første utbetaling, utvide lånet, føre nedbetalinger eller registrere renter og gebyrer. Har lånet allerede en saldo i inngående balanse, hopper du over første utbetaling.':
    'Registration does not create any vouchers yet. After creating the loan, you can post an initial drawdown, expand the loan, post repayments, or record interest and fees. If the loan already has a balance in the opening balance, skip the initial drawdown.',
  'Registreringen lager ingen bilag ennå. Etter opprettelse kan du trykke «Bokfør utbetaling» for nye lån, eller gå rett på «Bokfør neste termin» hvis lånet allerede ligger i inngående balanse.':
    'Registration does not create any vouchers yet. After creating the loan, click "Post drawdown" for new loans, or go straight to "Post next instalment" if the loan is already in the opening balance.',
  'Registrer lån': 'Register loan',
  'Utbytte gjelder aksjeselskap (AS)': 'Dividends apply to limited companies (AS)',
  'Dette regnskapet er registrert som enkeltpersonforetak (ENK). Et enkeltpersonforetak deler ikke ut aksjeutbytte over konto':
    'These books are registered as a sole proprietorship (ENK). A sole proprietorship does not distribute share dividends via accounts',
  '. I stedet fører du penger du tar ut til deg selv som privatuttak mot konto':
    '. Instead, record money you withdraw for yourself as private drawings against account',
  'Før privatuttak under Bokfør': 'Record private drawings under Post',
  'Uttak av egne gårdsprodukter (landbruk)': 'Withdrawals of own farm produce (agriculture)',
  'Nytt utbyttevedtak (AS)': 'New dividend resolution (AS)',
  'Registrer generalforsamlingens vedtak om ordinært utbytte, tilleggsutbytte eller ekstraordinært utbytte. Deretter bokfører du avsetningen (':
    "Record the general meeting's resolution for ordinary, additional, or extraordinary dividends. Then post the provision (",
  ') og registrerer full eller delvis utbetaling (': ') and record full or partial payout (',
  'Du har lesetilgang til dette regnskapet. Medlemmer med skrivetilgang kan registrere og bokføre utbytte.':
    'You have read-only access to these books. Members with write access can register and post dividends.',
  Vedtaksdato: 'Resolution date',
  'Type utbytte': 'Dividend type',
  'Ordinært utbytte': 'Ordinary dividend',
  Tilleggsutbytte: 'Additional dividend',
  'Ekstraordinært utbytte': 'Extraordinary dividend',
  'Samlet utbyttebeløp (kr)': 'Total dividend amount (NOK)',
  'Notat / generalforsamlingsprotokoll (valgfritt)': 'Note / general meeting minutes (optional)',
  'For eksempel Generalforsamling 15.05.2026 sak 4':
    'E.g. Annual general meeting 15.05.2026 item 4',
  'Registrer utbyttevedtak': 'Register dividend resolution',
  'Utbyttevedtak og utbetalinger': 'Dividend resolutions & payouts',
  'Ingen utbyttevedtak registrert ennå.': 'No dividend resolutions registered yet.',

  // --- /laan/ (dynamic script UI & helper labels) ---
  Avdrag: 'Principal',
  'Hovedstol / avdrag': 'Principal',
  Renter: 'Interest',
  'Renter (kr)': 'Interest (NOK)',
  'Sum termin': 'Total instalment',
  Restgjeld: 'Remaining balance',
  'Opprinnelig hovedstol': 'Original principal',
  'Utvidet gjeld': 'Loan expansions',
  'Gjenstående hovedstol': 'Remaining principal',
  'Nedbetalt avdrag': 'Principal repaid',
  'Betalte renter': 'Interest paid',
  'Bokførte renter': 'Booked interest',
  'Betalte gebyrer': 'Fees paid',
  'Bokfør utbetaling': 'Post drawdown',
  'Bokfør nedbetaling': 'Post repayment',
  'Bokfør neste termin': 'Post next instalment',
  'Utvid lån': 'Expand loan',
  'Renter og gebyr': 'Interest & fees',
  'Renter (lagt til lån)': 'Interest (added to loan)',
  'Påløpte renter (2960)': 'Accrued interest (2960)',
  Utvidelse: 'Expansion',
  'Fleksibelt lån': 'Flexible loan',
  'Betalt fra bank': 'Paid from bank',
  'Lagt til lånet (øker gjelden)': 'Added to loan (increases debt)',
  'Påløpt, ikke betalt (konto 2960)': 'Accrued, unpaid (account 2960)',
  'Hvordan føres det?': 'How should it be posted?',
  'For eksempel Innskudd fra eier': 'E.g. Owner loan injection',
  'For eksempel Delvis tilbakebetaling til eier': 'E.g. Partial repayment to owner',
  'For eksempel Renter 1. termin eller årsrenter': 'E.g. Period 1 interest or annual interest',
  'Bekreft utvidelse': 'Confirm expansion',
  'Bokfører utvidelse …': 'Posting expansion …',
  'Kunne ikke bokføre utvidelsen.': 'Could not post the loan expansion.',
  'Legg til renter eller gebyr i samme betaling': 'Add interest or fee to this payment',
  'Bokfører nedbetaling …': 'Posting repayment …',
  'Kunne ikke bokføre nedbetalingen.': 'Could not post the repayment.',
  'Bokfør renter og gebyr': 'Post interest & fees',
  'Bokfører renter …': 'Posting interest …',
  'Kunne ikke bokføre renter og gebyr.': 'Could not post interest and fees.',
  'Renter kostnadsføres nå og føres som kortsiktig gjeld på konto 2960 Påløpte renter.':
    'Interest is expensed now and recorded as short-term liability on account 2960 Accrued interest.',
  'Beløpet legges til lånet og øker gjenstående hovedstol uten bankoverføring.':
    'The amount is added to the loan and increases remaining principal with no bank transfer.',
  'Renter og eventuelle gebyrer betales fra valgt bankkonto.':
    'Interest and any fees are paid from the selected bank account.',
  'Sjekk at renter og gebyr er gyldige beløp med maks to desimaler.':
    'Check that interest and fee are valid amounts with at most two decimal places.',
  'Oppgi renter eller gebyr større enn null.': 'Enter interest or a fee greater than zero.',
  'Oppgi en gyldig hovedstol (0 eller høyere).': 'Enter a valid principal (0 or higher).',
  'Oppgi startdato.': 'Enter a start date.',
  'Oppgi et gyldig beløp større enn null.': 'Enter a valid amount greater than zero.',
  'Oppgi et beløp større enn null.': 'Enter an amount greater than zero.',
  'Skjul nedbetalingsplan': 'Hide amortisation schedule',
  'Vis nedbetalingsplan': 'Show amortisation schedule',
  'Beregner plan …': 'Calculating schedule …',
  'Kunne ikke hente nedbetalingsplanen.': 'Could not load the amortisation schedule.',
  'Slett lån': 'Delete loan',
  'Kunne ikke slette lånet.': 'Could not delete the loan.',
  'Kan ikke endres mens lånet har aktive bokførte hendelser.':
    'Cannot be changed while the loan has active posted events.',
  'Kan ikke endres etter at utbetalingen er bokført.':
    'Cannot be changed after the drawdown has been posted.',
  'Endringer oppdaterer låneopplysningene og nedbetalingsplanen fremover. Bilag som allerede er bokført i journalen LAAN, endres ikke.':
    'Changes update the loan details and amortisation schedule going forward. Vouchers already posted in journal LAAN are not altered.',
  'Oppgi både startdato og første forfallsdato.': 'Enter both start date and first due date.',
  'Kunne ikke oppdatere lånet.': 'Could not update the loan.',
  'Bokførte bilag kan ikke slettes, men Myntos reverserer alle aktive bilag i journalen LAAN med motpostering før lånet fjernes fra oversikten.':
    'Posted vouchers cannot be deleted, so Myntos reverses all active vouchers in journal LAAN with mirror entries before removing the loan from the overview.',
  'Alle bokførte hendelser på dette lånet er allerede reversert. Bilagene og reverseringene blir liggende i journalen LAAN, mens lånet fjernes fra oversikten.':
    'All posted events on this loan have already been reversed. The vouchers and reversals remain in journal LAAN, while the loan is removed from the overview.',
  'Lånet har ingen bokførte hendelser og fjernes permanent fra oversikten.':
    'The loan has no posted events and will be permanently removed from the overview.',
  'Dokumenter lagret under lånet blir liggende i Dokumentarkiv.':
    'Documents stored under this loan will remain in the Document archive.',
  'Begrunnelse for reversering (minst 10 tegn)': 'Reason for reversal (at least 10 characters)',
  'Forklar kort hvorfor lånet og bilagene skal reverseres':
    'Briefly explain why the loan and its vouchers should be reversed',
  'Reverser bilag og slett lån': 'Reverse vouchers and delete loan',
  'Reverserer og sletter …': 'Reversing and deleting …',
  'Kunne ikke reversere og slette lånet.': 'Could not reverse and delete the loan.',
  'Bokførte hendelser': 'Posted events',
  Utbetalingsdato: 'Disbursement date',
  'Bekreft utbetaling': 'Confirm payout',
  'Bokfører utbetaling …': 'Posting payout …',
  'Kunne ikke bokføre utbetalingen.': 'Could not post the payout.',
  'Bokfør terminbetaling eller ekstra avdrag': 'Post instalment payment or extra repayment',
  'Ordinær termin': 'Regular instalment',
  'Ekstra avdrag': 'Extra principal repayment',
  'Renter (konto 8150)': 'Interest (account 8150)',
  'Gebyr (konto 7770)': 'Fee (account 7770)',
  Betalingskonto: 'Payment account',
  'Bokfør betaling': 'Post payment',
  'Sjekk at avdrag, renter og gebyr er gyldige beløp med maks to desimaler.':
    'Check that principal, interest, and fee are valid amounts with at most two decimal places.',
  'Bokfører termin …': 'Posting instalment …',
  'Kunne ikke bokføre terminbetalingen.': 'Could not post the instalment payment.',
  Hendelse: 'Event',
  'Forklar kort hvorfor bilaget må reverseres': 'Briefly explain why the voucher must be reversed',
  'Vedtatt utbytte': 'Resolved dividend',
  Utbetalt: 'Paid out',
  'Gjenstående ubetalt': 'Remaining unpaid',
  'Bokfør avsetning (8920/2800)': 'Post provision (8920/2800)',
  'Bokfør utbetaling (2800/1920)': 'Post payout (2800/1920)',
  'Reverser avsetning': 'Reverse provision',
  'Slett utkast': 'Delete draft',
  'Utkastet til utbyttevedtak ble slettet.': 'The draft dividend resolution was deleted.',
  'Kunne ikke slette utkastet.': 'Could not delete the draft.',
  Utbetalingshistorikk: 'Payout history',
  'Bekreft avsetning': 'Confirm provision',
  'Bokfører avsetning …': 'Posting provision …',
  'Kunne ikke bokføre avsetningen.': 'Could not post the provision.',
  'Oppgi et gyldig utbetalingsbeløp større enn null.':
    'Enter a valid payout amount greater than zero.',
  'Utbetalt dato': 'Paid date',
  'Reverser utbetaling': 'Reverse payout',
  'Oppgi både lånenavn og långiver.': 'Enter both loan name and lender.',
  'Oppgi en gyldig hovedstol større enn null.': 'Enter a valid principal greater than zero.',
  'Oppgi en gyldig nominell årsrente (for eksempel 5,75).':
    'Enter a valid nominal annual interest rate (e.g. 5.75).',
  'Oppgi et gyldig termingebyr (0 eller høyere).': 'Enter a valid instalment fee (0 or higher).',
  'Løpetiden må være mellom 1 og 600 måneder.': 'Term must be between 1 and 600 months.',
  'Lagrer lån …': 'Saving loan …',
  'Lånet er registrert i oversikten.': 'The loan has been registered.',
  'Kunne ikke registrere lånet.': 'Could not register the loan.',
  'Oppgi et gyldig regnskapsår.': 'Enter a valid financial year.',
  'Oppgi et gyldig utbyttebeløp større enn null.':
    'Enter a valid dividend amount greater than zero.',
  'Lagrer vedtak …': 'Saving resolution …',
  'Utbyttevedtaket er registrert som utkast.': 'The dividend resolution has been saved as a draft.',
  'Kunne ikke registrere utbyttevedtaket.': 'Could not register the dividend resolution.',
  'Kunne ikke laste lån og utbytte.': 'Could not load loans and dividends.',
  Annuitetslån: 'Annuity loan',
  Serielån: 'Serial loan',
  Avdragsfritt: 'Interest-only',
  Nedbetalt: 'Paid off',
  Avsatt: 'Provisioned',
  'Delvis utbetalt': 'Partially paid out',

  // --- /likviditet/ (static markup & attributes) ---
  'Saldo fra banken': 'Balance from the bank',
  'Bokført i banken': 'Booked in bank',
  'Disponibelt i banken': 'Available in bank',
  'Avvik mot hovedbok': 'Difference vs general ledger',
  'Ventende PSD2-betalinger': 'Pending PSD2 payments',
  'Start fra saldoen i banken': 'Start from the bank balance',
  'Kontroller i bankavstemming →': 'Review in bank reconciliation →',
  'Se forventet banksaldo fremover beregnet direkte fra bokført saldo, åpne fakturaer, mva og lønnsforpliktelser.':
    'View your projected bank balance calculated directly from posted balances, open invoices, VAT, and payroll obligations.',
  'Henter likviditetsprognose …': 'Loading cash flow forecast …',
  Horisont: 'Horizon',
  'Velg prognosehorisont': 'Select forecast horizon',
  '30 dager': '30 days',
  '60 dager': '60 days',
  '180 dager': '180 days',
  'Inkluder i prognosen': 'Include in forecast',
  'Lønn, skattetrekk og AGA': "Payroll, withholding tax & employer's NIC",
  Diagramvisning: 'Chart view',
  'Velg tidsoppløsning': 'Select time granularity',
  'Per uke': 'Weekly',
  'Per måned': 'Monthly',
  'Viktig om likviditeten': 'Important cash flow notice',
  'Nøkkeltall for likviditet': 'Key cash flow metrics',
  'Diagrammer for likviditetsprognose': 'Cash flow forecast charts',
  'Forfalte poster': 'Overdue items',
  'Forfalte poster ligger før dagens dato og er holdt utenfor åpningssaldoen og tidslinjen over, slik at prognosen ikke antar automatisk betaling i dag. Følg dem opp direkte under kilden.':
    'Overdue items precede today and are excluded from the opening balance and timeline above so the forecast does not assume automatic payment today. Follow them up directly at the source.',
  'Forventede bevegelser': 'Expected cash movements',
  'Filtrer kategori': 'Filter category',
  'Ingen forventede inn- eller utbetalinger i denne perioden. Prognosen oppdateres automatisk når du utsteder fakturaer, registrerer leverandørfakturaer, legger inn faste fakturaer, bokfører mva eller registrerer ansatte under Lønn.':
    'No expected inflows or outflows in this period. The forecast updates automatically when you issue invoices, record supplier invoices, set up recurring invoices, post VAT, or register employees under Payroll.',
  'Forventet saldo': 'Projected balance',
  'Åpningssaldoen henter bokført saldo per i dag fra bank- og kontantkontoer (1920, 1900, andre 19xx-kontoer og kontoer merket som bankkonto). Forskuddstrekk legges på første norske virkedag etter lønningsdag (2026-reglene), arbeidsgiveravgift på 15. i oddetallsmåneder og mva på lovpålagt terminfrist justert for helg og norske helligdager.':
    "The opening balance takes today's posted balance from bank and cash accounts (1920, 1900, other 19xx accounts, and accounts marked as bank accounts). Withholding tax is placed on the first Norwegian business day after payday (2026 rules), employer's NIC on the 15th of odd-numbered months, and VAT on statutory filing deadlines adjusted for weekends and Norwegian public holidays.",

  // --- /likviditet/ (dynamic script UI & chart specs) ---
  'Varsel: forventet banksaldo går i minus': 'Warning: projected bank balance turns negative',
  'Merknader til likviditeten': 'Cash flow notices',
  'Nåværende banksaldo': 'Current bank balance',
  'Forventet sluttsaldo': 'Projected closing balance',
  'Laveste saldo': 'Lowest balance',
  'Inn / ut i perioden': 'Inflows / outflows in period',
  Beregnet: 'Projected',
  'Vi fikk ikke beregnet likviditetsprognosen akkurat nå.':
    'Could not calculate the cash flow forecast right now.',
  'Du må sette opp et selskap før du kan se likviditetsprognosen.':
    'You must set up a company before viewing the cash flow forecast.',
  'Vi fikk ikke lastet siden.': 'Could not load the page.',
  'Forventet banksaldo per måned': 'Projected bank balance by month',
  'Forventet banksaldo per uke': 'Projected bank balance by week',
  'Inn- og utbetalinger per måned': 'Inflows and outflows by month',
  'Inn- og utbetalinger per uke': 'Inflows and outflows by week',
  'Forventede innbetalinger (inn) og utbetalinger (ut) innenfor prognoseperioden.':
    'Expected inflows (in) and outflows (out) within the forecast period.',

  // --- /oppgjor/ (static markup & attributes) ---
  'Betalingsoppgjør og dagsoppgjør': 'Payment settlements & Z-reports',
  'Importer oppgjørsfiler fra Vipps, Stripe, Klarna, Zettle, SumUp eller Shopify, eller registrer dagsoppgjør (Z-rapport).':
    'Import settlement files from Vipps, Stripe, Klarna, Zettle, SumUp, or Shopify, or record daily cash settlements (Z-reports).',
  'Slik bokføres oppgjør og Z-rapporter': 'How settlements and Z-reports are posted',
  'Salg, refusjoner, gebyrer, flere mva-satser og eventuell kassedifferanse bokføres samlet og uforanderlig i journalen':
    'Sales, refunds, fees, multiple VAT rates, and any cash register variance are posted together and immutably in journal',
  'og fanges automatisk opp i mva-meldingen.':
    'and are automatically included in the VAT return.',
  'Henter oppgjør og Z-rapport …': 'Loading settlements and Z-report …',
  'Velg oppgjørstype': 'Select settlement type',
  'Betalingsoppgjør (CSV)': 'Payment settlement (CSV)',
  'Dagsoppgjør (Z-rapport)': 'Daily settlement (Z-report)',
  'Importer betalingsoppgjør (CSV)': 'Import payment settlement (CSV)',
  'Last opp oppgjørsrapport i CSV-format fra Vipps MobilePay, Stripe, Klarna, Zettle (PayPal), SumUp eller Shopify Payments (NOK). Gebyrer føres mva-fritt (kode 0) på konto 7770, og salget splittes automatisk etter valgt mva-kode før du godkjenner og bokfører bilaget.':
    'Upload a settlement report in CSV format from Vipps MobilePay, Stripe, Klarna, Zettle (PayPal), SumUp, or Shopify Payments (NOK). Fees are posted VAT-free (code 0) to account 7770, and sales are automatically split by the selected VAT code before you approve and post the voucher.',
  'Du har lesetilgang til dette regnskapet. Du kan lese og forhåndsvise oppgjørsfiler, men ikke bokføre bilag.':
    'You have read-only access to these books. You can read and preview settlement files, but not post vouchers.',
  'Åpne i bilagsregisteret': 'Open in voucher register',
  'Slipp CSV-fil her eller velg fil fra datamaskinen':
    'Drop CSV file here or choose a file from your computer',
  'Støtter Vipps MobilePay, Stripe, Klarna, Zettle, SumUp og Shopify Payments (UTF-8 eller Windows-1252, komma eller semikolon, inntil 5 MB)':
    'Supports Vipps MobilePay, Stripe, Klarna, Zettle, SumUp, and Shopify Payments (UTF-8 or Windows-1252, comma or semicolon, up to 5 MB)',
  'Automatisk gjenkjenning (Vipps / Stripe / Klarna / Zettle / SumUp / Shopify)':
    'Auto-detect (Vipps / Stripe / Klarna / Zettle / SumUp / Shopify)',
  'Vipps MobilePay': 'Vipps MobilePay',
  'Zettle (PayPal)': 'Zettle (PayPal)',
  'Shopify Payments': 'Shopify Payments',
  'MVA-kode for salg': 'Sales VAT code',
  'Gebyrkonto (mva-fritt, kode 0)': 'Fee account (VAT-free, code 0)',
  'La stå tom for automatisk tekst med leverandør og oppgjørsreferanse':
    'Leave blank for automatic text with provider and settlement reference',
  'Før netto til gode mot oppgjørskonto 1580 (fordring på betalingsformidler) i stedet for 1920 Bankinnskudd':
    'Post net receivable to clearing account 1580 (payment provider receivable) instead of 1920 Bank deposit',
  'Les fil og forhåndsvis': 'Read file & preview',
  'Forhåndsvisning av betalingsoppgjør': 'Payment settlement preview',
  Bruttosalg: 'Gross sales',
  Refusjoner: 'Refunds',
  'Gebyrer (7770, kode 0)': 'Fees (7770, code 0)',
  'Netto utbetaling': 'Net payout',
  'Bilagslinjer (debet = kredit)': 'Voucher lines (debit = credit)',
  'Vis leste transaksjonslinjer fra CSV': 'Show parsed CSV transaction rows',
  Rad: 'Row',
  'Bokfør oppgjør': 'Post settlement',
  'Registrer dagens salg per mva-sats og opptalte betalinger fra kassasystemets Z-rapport. Netto omsetning og utgående mva (konto 2700) beregnes automatisk, og en mindre kassedifferanse føres mot konto 7790 (manko) eller 3900 (overskudd).':
    "Record the day's sales by VAT rate and counted payments from your POS Z-report. Net turnover and output VAT (account 2700) are calculated automatically, and minor cash variance is posted to account 7790 (shortage) or 3900 (overage).",
  'Du har lesetilgang til dette regnskapet. Du kan forhåndsvise dagsoppgjør, men ikke bokføre bilag.':
    'You have read-only access to these books. You can preview daily settlements, but not post vouchers.',
  'Z-rapportnummer': 'Z-report number',
  'Z-0042': 'Z-0042',
  'Dagsoppgjør kasse 1': 'Daily settlement register 1',
  'Salg per mva-sats (brutto inkl. mva)': 'Sales by VAT rate (gross incl. VAT)',
  'Oppgi brutto salgstall direkte fra Z-rapporten for hver mva-sats.':
    'Enter gross sales figures directly from the Z-report for each VAT rate.',
  'Legg til salgslinje': 'Add sales line',
  Betalingsmåter: 'Payment methods',
  'Kontant føres på 1900, bankkort og Vipps på 1580 eller 1920, gavekort på 2900.':
    'Cash is posted to 1900, card and Vipps to 1580 or 1920, and gift cards to 2900.',
  'Legg til betalingsmåte': 'Add payment method',
  'Sum salg (brutto):': 'Total sales (gross):',
  'Sum betalinger:': 'Total payments:',
  'Ikke utfylt': 'Not filled in',
  'Fyll inn salg og betalingsmåter for å kontrollere balansen.':
    'Enter sales and payment methods to check the balance.',
  'Tillat kassedifferanse (manko på konto 7790 / overskudd på konto 3900)':
    'Allow cash register variance (shortage to account 7790 / overage to account 3900)',
  'Begrunnelse for kassedifferanse (påkrevd ved avvik over 100 kr)':
    'Reason for cash variance (required for variance over NOK 100)',
  'For eksempel tellefeil i kasse ved skiftbytte': 'E.g. cash counting error at shift handover',
  'Nullstill skjema': 'Reset form',
  'Forhåndsvisning av dagsoppgjør': 'Daily settlement preview',
  'I balanse': 'Balanced',
  'Brutto salg': 'Gross sales',
  'Netto salg eks. mva': 'Net sales excl. VAT',
  'Utgående mva (2700)': 'Output VAT (2700)',
  'Sum betalinger': 'Total payments',
  Kassedifferanse: 'Cash variance',
  'Bokfør dagsoppgjør': 'Post daily settlement',

  // --- /oppgjor/ (dynamic script UI & helper labels) ---
  'Standard for mva-koden (3000 / 3100)': 'Default for VAT code (3000 / 3100)',
  'Merknader fra innlesingen': 'Import notices',
  Merknader: 'Notices',
  'Leser fil …': 'Reading file …',
  'Velg en CSV-fil fra Vipps, Stripe, Klarna, Zettle, SumUp eller Shopify Payments først.':
    'Choose a CSV file from Vipps, Stripe, Klarna, Zettle, SumUp, or Shopify Payments first.',
  'Kunne ikke lese oppgjørsfilen.': 'Could not read the settlement file.',
  'Du har ikke tilgang til å bokføre bilag i dette selskapet.':
    'You do not have permission to post vouchers in this company.',
  'Les og forhåndsvis en oppgjørsfil før du bokfører.':
    'Read and preview a settlement file before posting.',
  'Betalingsoppgjøret er': 'The payment settlement has been',
  'Dagsoppgjøret er': 'The daily settlement has been',
  'Kunne ikke bokføre betalingsoppgjøret.': 'Could not post the payment settlement.',
  'MVA-kode': 'VAT code',
  'Brutto beløp (inkl. mva)': 'Gross amount (incl. VAT)',
  Betalingsmåte: 'Payment method',
  'Salg og betalinger stemmer på øret.': 'Sales and payments match to the exact øre.',
  Kassamanko: 'Cash shortage',
  Kassaoverskudd: 'Cash overage',
  'Ugyldig tall': 'Invalid number',
  'Kontroller beløpene: bruk positive tall med inntil to desimaler.':
    'Check the amounts: use positive numbers with up to two decimal places.',
  'Velg en gyldig oppgjørsdato.': 'Choose a valid settlement date.',
  'Alle salgslinjer må ha et gyldig bruttobeløp større enn null.':
    'All sales lines must have a valid gross amount greater than zero.',
  'Alle betalingslinjer må ha et gyldig beløp større enn null.':
    'All payment lines must have a valid amount greater than zero.',
  'Beregner bilag …': 'Calculating voucher …',
  'Kunne ikke forhåndsvise dagsoppgjøret.': 'Could not preview the daily settlement.',
  'Forhåndsvis dagsoppgjøret før du bokfører.': 'Preview the daily settlement before posting.',
  'Kunne ikke bokføre dagsoppgjøret.': 'Could not post the daily settlement.',
  'Opprett et selskap før du bruker oppgjør og Z-rapport.':
    'Create a company before using settlements and Z-reports.',
  'Kunne ikke laste kontoplan for oppgjør.':
    'Could not load the chart of accounts for settlements.',
  'Kode 3: Utgående mva 25 % (høy sats)': 'Code 3: Output VAT 25% (standard rate)',
  'Kode 31: Utgående mva 15 % (næringsmidler)': 'Code 31: Output VAT 15% (foodstuffs)',
  'Kode 33: Utgående mva 12 % (lav sats)': 'Code 33: Output VAT 12% (low rate)',
  'Kode 5: Fritatt for mva (0 %)': 'Code 5: Zero-rated VAT (0%)',
  'Kode 6: Unntatt fra mva-loven (0 %)': 'Code 6: Exempt from VAT Act (0%)',
  'Kode 0: Ingen mva (ikke mva-registrert)': 'Code 0: No VAT (not VAT-registered)',
  'Automatisk gjenkjenning (Vipps / Stripe / Klarna)': 'Auto-detect (Vipps / Stripe / Klarna)',
  Salg: 'Sale',
  Refusjon: 'Refund',
  Justering: 'Adjustment',
  Kontant: 'Cash',
  'Bankkort / terminal': 'Debit/credit card / terminal',
  'Gavekort / tilgodelapp': 'Gift card / store credit',
  'Annet betalingsmiddel': 'Other payment method',
  '1900 Kontanter': '1900 Cash',
  '1580 Fordringer på kortselskap og betalingsformidlere':
    '1580 Receivables from card issuers & payment providers',
  '1920 Bankinnskudd': '1920 Bank deposit',
  '2900 Forskudd fra kunder / gavekort': '2900 Customer prepayments / gift cards',

  // --- /verdipapirer/ (static markup & attributes) ---
  'Før aksjer, fond, obligasjoner og meglerkontoer (1960) rett i regnskapet med automatiske bilag, fritaksmetoden og skattemessige formuesverdier.':
    'Book shares, funds, bonds, and brokerage accounts (1960) directly into your ledger with automatic vouchers, the participation exemption, and tax wealth valuations.',
  'Inntektsår for verdipapirer og formue': 'Income year for securities and wealth',
  'Inntektsår for formuesverdier': 'Income year for wealth valuations',
  'Til Skattemelding': 'To Tax return',
  'Før overføringer til meglerkonto (': 'Post transfers to brokerage accounts (',
  '), kjøp, salg, utbytte og verdiendringer i journalen': '), purchases, sales, dividends, and valuation changes in journal',
  ', med direkte kobling til': ', directly wired into',
  'Slik føres meglerkontoer (1960), verdipapirer og fritaksmetoden':
    'How brokerage accounts (1960), securities, and the participation exemption work',
  'Kontoer hos aksjemegler (for eksempel Nordnet) eller utenlandske banker opprettes som egne underkontoer av':
    'Accounts at a stockbroker (for example Nordnet) or foreign banks are created as dedicated sub-accounts under',
  'i kontoplanen. Overfør penger fra driftskontoen (':
    'in the chart of accounts. Transfer funds from your operating account (',
  'til': 'to',
  '), og bokfør kjøp (inkludert kurtasje i kostprisen), salg (FIFO eller gjennomsnittskostpris), utbytte og årsavslutning rett fra tabellen. Alle bilag kan spores i':
    '), and book purchases (including brokerage fees in cost basis), sales (FIFO or average cost), dividends, and year-end adjustments straight from the table. All vouchers can be traced in',
  bilagsoversikten: 'the voucher journal',
  'og reverseres med begrunnelse ved feil.': 'and reversed with an explanation if posted in error.',
  'Registrer eide aksjer, fond og skattemessige formuesverdier for direkte bruk i':
    'Register owned shares, funds, and tax wealth values for direct use in',
  skattemeldingen: 'the tax return',
  'Slik brukes tallene i skattemeldingen': 'How the figures are used in the tax return',
  'Verdipapirene og skattemessige formuesverdier for fast eiendom og aksjer (når de skiller seg fra bokført verdi) brukes direkte i beregningen av permanente forskjeller etter fritaksmetoden og i formuesberegningen.':
    'Owned securities and tax wealth valuations for real estate and shares (when they differ from book value) are used directly when calculating permanent differences under the participation exemption (fritaksmetoden) and taxable wealth.',
  'Henter verdipapirer og formue …': 'Loading securities and wealth valuations …',
  'Bokført verdi verdipapirer': 'Book value of securities',
  '0 aktive poster': '0 active holdings',
  'Saldo megler- og 1960-kontoer': 'Brokerage & 1960 accounts balance',
  'Ingen 1960-konto ennå': 'No 1960 account yet',
  'Fritaksmetoden (': 'Participation exemption (',
  'Kostpris verdipapirer': 'Securities cost basis',
  'Utbytte (fritaksmetoden)': 'Dividends (participation exemption)',
  '3 %-regel: 0,00 kr': '3% rule: NOK 0.00',
  'Bokført verdi (formueposter)': 'Book value (wealth items)',
  'Skattemessig formuesverdi (': 'Tax wealth value (',
  'Forskjell: 0,00 kr': 'Difference: NOK 0.00',
  'Megler- og bankkontoer (1960)': 'Brokerage and bank accounts (1960)',
  'Bokført saldo per': 'Booked balance as of',
  '. Meglerkontoer og utenlandske bankkontoer får automatisk egne underkontoer av':
    '. Brokerage accounts and foreign bank accounts automatically receive sub-accounts under',
  'og kan også brukes i': 'and can also be used in',
  bankavstemming: 'bank reconciliation',
  'Administrer kontoer': 'Manage accounts',
  'Bokført saldo': 'Booked balance',
  'Har selskapet saldo hos Nordnet, en annen aksjemegler eller en utenlandsk bank? Legg den til som meglerkonto nedenfor, så oppretter Myntos automatisk en underkonto av':
    'Does the company hold a balance at Nordnet, another stockbroker, or a foreign bank? Add it as a brokerage account below, and Myntos will automatically create a sub-account under',
  'i kontoplanen.': 'in the chart of accounts.',
  'Overfør mellom bank- og meglerkonto': 'Transfer between bank and brokerage account',
  'Fra konto': 'From account',
  'Til konto': 'To account',
  '(valgfritt, konto 7770)': '(optional, account 7770)',
  'f.eks. Overføring til Nordnet AF-konto': 'e.g. Transfer to Nordnet brokerage',
  'Bokfør overføring': 'Post transfer',
  'Legg til megler- eller utenlandsk konto (1960)': 'Add brokerage or foreign account (1960)',
  'Aksjemegler / investeringskonto (1960)': 'Stockbroker / investment account (1960)',
  'Utenlandsk bankkonto (1960)': 'Foreign bank account (1960)',
  'Annen innskuddskonto (1960)': 'Other deposit account (1960)',
  'Navn på kontoen': 'Account name',
  'f.eks. Nordnet AF-konto eller Wise EUR': 'e.g. Nordnet brokerage or Wise EUR',
  'Kontonummer / kundenummer / IBAN': 'Account number / client ID / IBAN',
  'f.eks. Nordnet 12345678 eller DE89...': 'e.g. Nordnet 12345678 or DE89...',
  'Opprett konto (1960)': 'Create account (1960)',
  CHF: 'CHF',
  'Bokførte kontooverføringer (': 'Posted account transfers (',
  'Fra → til': 'From → to',
  'Eide verdipapirer': 'Owned securities',
  'Registrer verdipapiret og bruk Kjøp, Salg, Utbytte og Verdi for å bokføre rett i hovedboken. For aksjeselskap gir aksjer innenfor fritaksmetoden (skatteloven § 2-38) skattefritt utbytte (med 3 % sjablonginntekt) og skattefri gevinst.':
    'Register each security and use Buy, Sell, Dividend, and Value to post straight to the general ledger. For limited companies (AS), shares covered by the participation exemption (Tax Act § 2-38) receive tax-exempt dividends (subject to the 3% rule) and tax-exempt gains.',
  'For aksjeselskap gir aksjer innenfor fritaksmetoden (skatteloven § 2-38) skattefritt utbytte (med 3 % sjablonginntekt) og skattefri gevinst ved realisasjon.':
    'For limited companies (AS), shares covered by the participation exemption (Tax Act § 2-38) receive tax-exempt dividends (subject to the 3% taxable inclusion rule) and tax-exempt capital gains on realisation.',
  Snittkost: 'Avg cost',
  'Realisert gevinst/tap': 'Realised gain/loss',
  Fritak: 'Exempt',
  Fritaksmetoden: 'Participation exemption',
  'Ingen eide verdipapirer er registrert ennå.': 'No owned securities registered yet.',
  'Legg til verdipapir': 'Add security',
  'Antall, kostpris, konto, utbytte og gevinst/tap styres av bokførte bilag i journal':
    'Quantity, cost basis, account, dividends, and gain/loss are maintained by posted vouchers in journal',
  '. Bruk Kjøp, Salg, Utbytte, Verdi eller Reverser i historikken for å endre tallene.':
    '. Use Buy, Sell, Dividend, Value, or Reverse in the history to adjust these figures.',
  'f.eks. Equinor ASA': 'e.g. Equinor ASA',
  'Norsk aksje': 'Norwegian share',
  'Utenlandsk aksje': 'Foreign share',
  Aksjefond: 'Equity fund',
  Rentefond: 'Fixed-income fund',
  Obligasjon: 'Bond',
  'Annet verdipapir': 'Other security',
  '1350 · Aksjer og andeler (anleggsmiddel)': '1350 · Shares and units (fixed asset)',
  '1810 · Markedsbaserte aksjer (omløpsmiddel)': '1810 · Market-based shares (current asset)',
  '1800 · Aksjer i samme konsern': '1800 · Shares in group companies',
  '1830 · Markedsbaserte obligasjoner': '1830 · Market-based bonds',
  '1360 · Obligasjoner (anleggsmiddel)': '1360 · Bonds (fixed asset)',
  '1880 · Andre finansielle instrumenter': '1880 · Other financial instruments',
  'Standard meglerkonto': 'Default brokerage account',
  'Ingen fast (velges ved føring)': 'None fixed (chosen on booking)',
  ISIN: 'ISIN',
  'f.eks. NO0010096985': 'e.g. NO0010096985',
  Landkode: 'Country code',
  Regnskapskonto: 'Ledger account',
  'Inngående antall': 'Opening quantity',
  '(0 ved nykjøp)': '(0 for new purchase)',
  'Inngående kostpris': 'Opening cost basis',
  '(0,00 ved nykjøp)': '(0.00 for new purchase)',
  'Mottatt utbytte': 'Dividends received',
  '(uten bilag)': '(without voucher)',
  'Kostpris (inngangsverdi)': 'Cost basis (acquisition cost)',
  'Mottatt utbytte i året': 'Dividends received during the year',
  'Realisert gevinst / tap (-)': 'Realised gain / loss (-)',
  'Anskaffet dato': 'Acquisition date',
  'Realisert dato': 'Disposal date',
  'Omfattet av fritaksmetoden (skatteloven § 2-38, gjelder aksjeselskap)':
    'Covered by the participation exemption (Tax Act § 2-38, applies to AS companies)',
  'Lagre verdipapir': 'Save security',
  'Avstemming mot hovedboken': 'General ledger reconciliation',
  Verdipapirregister: 'Securities register',
  'Skattemessige formuesverdier for': 'Tax wealth valuations for',
  'For fast eiendom og aksjer brukes skattemessig formuesverdi i stedet for bokført verdi i skattemeldingen. Når en verdi er registrert her, tas den automatisk inn i formuespostene for inntektsåret.':
    'For real estate and shares, the tax wealth value is used instead of book value in the tax return. Once recorded here, it is automatically included in the wealth items for the income year.',
  'Kommune / gnr/bnr': 'Municipality / title no.',
  'Ingen skattemessige formuesverdier er registrert for dette inntektsåret.':
    'No tax wealth valuations are registered for this income year.',
  'Registrer formuesverdi': 'Register wealth valuation',
  'Type eiendel': 'Asset type',
  'Fast eiendom': 'Real estate',
  'Verdipapir / aksje': 'Security / share',
  'Annen eiendel': 'Other asset',
  'f.eks. Næringseiendom Storgata 10 eller Equinor ASA':
    'e.g. Commercial property Storgata 10 or Equinor ASA',
  'Knytt til verdipapir': 'Link to security',
  Kommunenummer: 'Municipality code',
  '(eiendom, 4 sifre)': '(property, 4 digits)',
  'Gnr/bnr': 'Title / parcel no. (gnr/bnr)',
  '(eiendom)': '(property)',
  'f.eks. 12/34': 'e.g. 12/34',
  'Bokført verdi i balansen': 'Book value on balance sheet',
  'Skattemessig formuesverdi': 'Tax wealth value',
  'Lagre formuesverdi': 'Save wealth valuation',
  Handelsdato: 'Trade date',
  'Antall andeler / aksjer': 'Number of shares / units',
  'Kjøpesum uten kurtasje (kr)': 'Purchase price excl. fee (NOK)',
  'Kurtasje / gebyr (kr)': 'Brokerage / fee (NOK)',
  'Betalt fra konto': 'Paid from account',
  'f.eks. Kjøp via Nordnet': 'e.g. Purchase via Nordnet',
  'Bokfør kjøp': 'Post purchase',
  'Antall som selges': 'Quantity to sell',
  'Selg alt': 'Sell all',
  'Brutto salgssum (kr)': 'Gross sale proceeds (NOK)',
  'Utbetalt til konto': 'Paid into account',
  Kostprismetode: 'Cost basis method',
  'FIFO (først inn, først ut)': 'FIFO (first in, first out)',
  Gjennomsnittskostpris: 'Average cost',
  'Bokfør salg': 'Post sale',
  'Brutto utbytte (kr)': 'Gross dividend (NOK)',
  'Utenlandsk kildeskatt (kr)': 'Foreign withholding tax (NOK)',
  Inntektskonto: 'Income account',
  '8090 · Annen finansinntekt / aksjeutbytte': '8090 · Other financial income / share dividends',
  '8050 · Annen renteinntekt / konsernutbytte': '8050 · Other interest income / group dividends',
  '8079 · Annen finansinntekt': '8079 · Other financial income',
  'Bokfør utbytte': 'Post dividend',
  'Dato (vanligvis 31.12.)': 'Date (usually 31 Dec)',
  'Ny bokført verdi (kr)': 'New book value (NOK)',
  'f.eks. Markedsverdi per 31.12.': 'e.g. Market value as of 31 Dec',
  'Bokfør verdiendring': 'Post valuation change',
  'f.eks. Feil beløp overført, føres på nytt med rett beløp':
    'e.g. Wrong amount transferred, rebooking with correct amount',
  'Reverser overføring': 'Reverse transfer',

  // --- /verdipapirer/ (dynamic script UI & validation) ---
  'Oppdater verdipapir': 'Update security',
  'Verdipapiret er slettet.': 'The security has been deleted.',
  'Klarte ikke å slette verdipapiret.': 'Could not delete the security.',
  'Oppdater formuesverdi': 'Update wealth valuation',
  'Formuesverdien er slettet.': 'The wealth valuation has been deleted.',
  'Klarte ikke å slette formuesverdien.': 'Could not delete the wealth valuation.',
  'Oppgi navn på verdipapiret.': 'Enter the name of the security.',
  'Kontroller at antall og beløp er gyldige tall.':
    'Check that quantity and amounts are valid numbers.',
  'Verdipapiret er lagret.': 'The security has been saved.',
  'Klarte ikke å lagre verdipapiret.': 'Could not save the security.',
  'Oppgi beskrivelse av eiendelen.': 'Enter a description of the asset.',
  'Oppgi gyldige beløp for bokført verdi og skattemessig formuesverdi.':
    'Enter valid amounts for book value and tax wealth value.',
  'Formuesverdien er lagret.': 'The wealth valuation has been saved.',
  'Klarte ikke å lagre formuesverdien.': 'Could not save the wealth valuation.',
  'Vi fikk ikke hentet året.': 'Could not load the year.',
  'Vi fikk ikke hentet verdipapirer og formue.':
    'Could not load securities and wealth valuations.',
  'Kommunenummer må være 4 sifre (for eksempel 0301).':
    'Municipality code must be 4 digits (e.g. 0301).',
  'Organisasjonsnummer må være 9 sifre.': 'Organisation number must be 9 digits.',

  // --- Dynamic UI strings across bank, payments, corporate cards & cash flow ---
  'Avstemt mot bilag': 'Reconciled against voucher',
  'Banksamtykke opprettet.': 'Bank consent created.',
  'Godkjenning startet.': 'Approval started.',
  'QR-kode oppdatert.': 'QR code updated.',
  'Venter på signering': 'Awaiting signature',
  'Signer avtale': 'Sign agreement',
  'Godkjent hos ZTL': 'Approved with ZTL',
  'Ingen banker lastet ennå': 'No banks loaded yet',
  'Kurv ikke støttet': 'Basket not supported',
  'Ingen aktive tilkoblede kontoer ennå': 'No active connected accounts yet',
  'Ikke registrert under Selskapet ennå': 'Not registered under Company yet',
  'Synkroniser til bankavstemming': 'Sync to bank reconciliation',
  'Ingen godkjente betalingsbunter klare': 'No approved payment batches ready',
  'Valutakurs utløpt – oppdater valutakurs før godkjenning':
    'Exchange rate expired – refresh exchange rate before approving',
  'Termin (FWD)': 'Forward (FWD)',
  'Advarsel: beløpet overstiger disponibel saldo på konto.':
    'Warning: the amount exceeds the available account balance.',
  'Oppdater valutakurs': 'Refresh exchange rate',
  'Godkjenn i bank (BankID)': 'Approve in bank (BankID)',
  '2. godkjenning i bank (BankID)': '2nd approval in bank (BankID)',
  'Avbryt betaling': 'Cancel payment',
  'Fullfør BankID i banken': 'Complete BankID in bank',
  'Fikk ikke oppdatert samtykkestatus.': 'Could not refresh consent status.',
  'Banksamtykket er tilbakekalt.': 'The bank consent has been revoked.',
  'Fikk ikke tilbakekalt samtykket.': 'Could not revoke the consent.',
  'Fikk ikke hentet kontosaldo.': 'Could not fetch account balance.',
  'Fikk ikke synkronisert transaksjoner fra banken.':
    'Could not sync transactions from the bank.',
  'Legg inn minst en betaling.': 'Add at least one payment.',
  'Fikk ikke opprettet betalingen i banken.': 'Could not create the payment in the bank.',
  'Kryss av for at du inngår en bindende valutakursavtale (med kanselleringsgebyr ved avbrudd) før godkjenning.':
    'Confirm that you are entering a binding exchange rate agreement (with a cancellation fee on cancellation) before approving.',
  'Fikk ikke startet BankID-godkjenning.': 'Could not start BankID approval.',
  'Fikk ikke hentet betalingsstatus fra banken.':
    'Could not fetch payment status from the bank.',
  'Ny valutakurs hentet fra ZTL. Godkjenn før nedtellingen utløper.':
    'New exchange rate fetched from ZTL. Approve before the countdown expires.',
  'Fikk ikke hentet ny valutakurs.': 'Could not fetch a new exchange rate.',
  'Banken krever BankID for å bekrefte kanselleringen.':
    'The bank requires BankID to confirm the cancellation.',
  'Fikk ikke kansellert betalingen.': 'Could not cancel the payment.',
  'Tilbake fra banken – status er oppdatert fra ZTL.':
    'Back from the bank – status has been updated from ZTL.',
  'Delvis signert: venter på BankID-signering fra en 2. godkjenner (to-personers kontroll).':
    'Partially signed: awaiting BankID signing from a 2nd approver (dual control).',
  'Banken krever bekreftelse på SMS før betalingen fullføres.':
    'The bank requires SMS confirmation before the payment is completed.',
  'Ikke tilstrekkelig dekning på konto. Banken prøver igjen før eventuell avvisning.':
    'Insufficient funds in account. The bank will retry before declining.',
  'Kansellert av bruker eller i nettbank.': 'Cancelled by user or in online banking.',
  'Valutakurs utløpt før godkjenning.': 'Exchange rate expired before approval.',
  Startet: 'Started',
  Behandles: 'Processing',

  // --- /bank/ & /betalinger/ Workstream 3 PSD2 reconciliation & entry details ---
  'Synkroniserer alle kontoer …': 'Syncing all accounts …',
  Bankdetaljer: 'Bank details',
  'Henter bankdetaljer …': 'Loading bank details …',
  'Betalt via PSD2': 'Paid via PSD2',
  'Bokfør PSD2-betaling': 'Post PSD2 payment',
  'Vi fikk ikke bokført PSD2-betalingen.': 'Could not post the PSD2 payment.',
  'MVA-oppgjør': 'VAT settlement',
  'Transaksjons-ID': 'Transaction ID',
  Valuteringsdato: 'Value date',
  'End-to-End-ID': 'End-to-End ID',
  'Referanse / KID': 'Reference / KID',
  'Melding fra banken': 'Message from bank',
  'Banken returnerte ingen ekstra detaljer for denne transaksjonen.':
    'The bank returned no additional details for this transaction.',
  'Vi fikk ikke hentet bankdetaljer for denne linjen.':
    'Could not load bank details for this line.',
  'Vi fikk ikke synkronisert kontoene fra banken.':
    'Could not sync accounts from the bank.',
  'Live saldo (PSD2)': 'Live balance (PSD2)',
  Tilkoblet: 'Connected',
  'Fikk ikke bokført PSD2-betalingen.': 'Could not post the PSD2 payment.',
  'Matcher utført PSD2-betaling i Myntos': 'Matches completed PSD2 payment in Myntos',
  'Betalt direkte via PSD2 i Myntos': 'Paid directly via PSD2 in Myntos',

  // --- PSD2 pay-per-payment fee agreement & paid-tier gate (/betalinger/) ---
  'Automatisk bankkobling (PSD2) krever betalt abonnement':
    'Automatic bank integration (PSD2) requires a paid subscription',
  'Se betalte planer': 'View paid plans',
  'Priser og gebyravtale for bankbetalinger': 'Pricing and fee agreement for bank payments',
  'Utgående PSD2-betalinger faktureres etterskuddsvis per gjennomført transaksjon. Påløpte gebyrer samles opp fra måned til måned og faktureres månedlig først når samlet beløp når 100,00 kr (eks. mva).':
    'Outgoing PSD2 payments are billed in arrears per completed transaction. Accrued fees roll over from month to month and are invoiced monthly only once the total reaches NOK 100.00 (excl. VAT).',
  'Ikke godkjent': 'Not accepted',
  'Valgfritt i sandbox': 'Optional in sandbox',
  'Må godtas på nytt': 'Needs re-acceptance',
  'Innenlands betaling': 'Domestic payment',
  'eks. mva per gjennomført betaling': 'excl. VAT per completed payment',
  'Innenlands lønn': 'Domestic payroll',
  'eks. mva per lønnstransaksjon': 'excl. VAT per salary transaction',
  'per gjennomført betaling': 'per completed payment',
  'Påløpt ufakturert: 0,00 kr av 100,00 kr (eks. mva)':
    'Accrued unbilled: NOK 0.00 of NOK 100.00 (excl. VAT)',
  'Påløpte betalingsgebyrer mot månedlig faktureringsterskel':
    'Accrued payment fees toward monthly invoicing threshold',
  'Faktura-e-post (valgfritt)': 'Billing email (optional)',
  'Standard e-post fra selskapet eller abonnementet':
    'Default email from the company or subscription',
  'Jeg bekrefter at jeg har fullmakt til å binde selskapet, og godtar at gjennomførte bankbetalinger via PSD2 faktureres med 2,50 kr per innenlands betaling, 5,00 kr per innenlands lønnstransaksjon og 0 kr for utenlandsbetaling (eks. mva), samlet månedlig når beløpet når 100 kr.':
    'I confirm I am authorised to bind the company and agree that completed PSD2 bank payments are billed at NOK 2.50 per domestic payment, NOK 5.00 per domestic salary transaction, and NOK 0 for international payments (excl. VAT), invoiced monthly once accrued fees reach NOK 100.',
  'Godta betalingsgebyrer': 'Accept payment fees',
  'Trekk tilbake gebyravtale': 'Revoke fee agreement',
  'Hvis du trekker tilbake gebyravtalen, blokkeres nye utgående PSD2-betalinger til en eier godtar vilkårene på nytt. Allerede påløpte gebyrer påvirkes ikke.':
    'Revoking the fee agreement blocks new outgoing PSD2 payments until an owner accepts the terms again. Already accrued fees are unaffected.',
  'Bekreft tilbaketrekking': 'Confirm revocation',
  'Siste registrerte transaksjonsgebyrer': 'Recent recorded transaction fees',
  'Godta gebyravtalen i «Priser og gebyravtale for bankbetalinger» over før du sender utgående betalinger via PSD2.':
    'Accept the fee agreement under "Pricing and fee agreement for bank payments" above before sending outgoing PSD2 payments.',
  'Klar for neste månedlige faktura': 'Ready for next monthly invoice',
  'Aktiver et betalt abonnement under Planer før du kan godta gebyravtalen for PSD2-betalinger.':
    'Activate a paid subscription under Plans before accepting the PSD2 payment fee agreement.',
  'Bare selskapets eier (faktureringstilgang) kan godta eller tilbakekalle gebyravtalen for bankbetalinger.':
    'Only a company owner (billing permission) can accept or revoke the bank payment fee agreement.',
  'Kryss av for å bekrefte prisene før du godtar gebyravtalen.':
    'Tick the box to confirm the pricing before accepting the fee agreement.',
  'Gebyravtale for bankbetalinger er lagret. Du kan nå sende og godkjenne PSD2-betalinger.':
    'Bank payment fee agreement saved. You can now initiate and approve PSD2 payments.',
  'Fikk ikke lagret gebyravtalen.': 'Could not save the fee agreement.',
  'Gebyravtalen er trukket tilbake. Nye utgående PSD2-betalinger krever nytt samtykke.':
    'The fee agreement has been revoked. New outgoing PSD2 payments require renewed consent.',
  'Fikk ikke trukket tilbake gebyravtalen.': 'Could not revoke the fee agreement.',
  'Du må godta prisene for bankbetalinger i «Priser og gebyravtale for bankbetalinger» før du kan sende utgående PSD2-betalinger.':
    'You must accept the bank payment pricing under "Pricing and fee agreement for bank payments" before sending outgoing PSD2 payments.',
  'Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement. På gratisplanen og i prøveperiode kan du fortsatt bruke camt.053, OCR/camt.054 og pain.001 helt gratis.':
    'Automatic bank integration (PSD2) requires an active paid subscription. On the free plan and during a free trial you can still use camt.053, OCR/camt.054, and pain.001 completely free.',
  'Filtrer bankbevegelser': 'Filter bank transactions',
  'Hurtigfilter for uavstemte banklinjer': 'Quick filters for unreconciled bank lines',
  'Kort- og transaksjonsgebyr fra banken (krever ikke eget vedlegg)':
    'Bank card/transaction fee (no separate receipt required)',
  'Bankgebyr fra banken (krever ikke eget vedlegg)':
    'Bank fee (no separate receipt required)',
  'Renteinntekt fra banken (krever ikke eget vedlegg)':
    'Bank interest income (no separate receipt required)',
  'Rentekostnad fra banken (krever ikke eget vedlegg)':
    'Bank interest expense (no separate receipt required)',
  'Beløpet stemmer med valutakursen fra banken':
    "Amount matches the bank's currency conversion",
  'Motpart, melding eller KID …': 'Counterparty, message, or KID …',
  'Før betaling av kortgjeld (2385)': 'Record card liability payment (2385)',
  'Butikk eller tekst': 'Merchant or description',
  'Gjør opp kortgjeld': 'Settle card balance',
  '89 - Tjenester fra utlandet 12 %, uten fradragsrett':
    '89 - Services from abroad 12%, non-deductible',
  'KID-en stemmer med mottatt EHF': 'KID reference matches the received EHF',
  'Samme beløp som mottatt EHF': 'Same amount as the received EHF',
  'Fakturanummeret står i bankteksten': 'Invoice number appears in the bank text',
  'Leverandørnavnet stemmer med banklinjen': 'Supplier name matches the bank line',
  'Betalt nær faktura- eller forfallsdato': 'Paid near the invoice or due date',
  'KID-en stemmer med dokumentet i Innboks': 'KID reference matches the document in Inbox',
  'Samme beløp som lest fra dokumentet': 'Same amount as read from the document',
  'Navnet stemmer med mottatt bilag': 'Name matches the received document',
  'Teksten stemmer med emne eller filnavn i Innboks': 'Text matches the subject or filename in Inbox',
  'Samme dato som dokumentet': 'Same date as the document',
  'Nær dokumentdatoen': 'Near the document date',
  'Mottatt rett ved bankdatoen': 'Received close to the bank date',
  'Mottatt i nærheten av bankdatoen': 'Received near the bank date',
  'Henter dokument …': 'Loading document …',
  'Last ned fil': 'Download file',
  'Nettleseren støtter ikke innebygd PDF-visning. Bruk «Last ned fil» under for å åpne dokumentet.':
    'Your browser does not support inline PDF viewing. Use "Download file" below to open the document.',
  'Bokfør synkroniserte oppgjør fra tilkoblede nettbutikker og kassasystemer under':
    'Book synced settlements from connected webshops and POS systems under',
  ', importer CSV-oppgjør eller registrer dagsoppgjør (Z-rapport).':
    ', import CSV settlements, or record daily cash settlements (Z-report).',
  'Synkroniserte oppgjør': 'Synced settlements',
  'Oppgjør og dagssalg hentet fra tilkoblede nettbutikker, betalingsformidlere og kassasystemer. Kontroller foreslått kontering og mva-splitt, eller bokfør alle klare med ett klikk.':
    'Settlements and daily sales synced from connected webshops, payment providers, and POS systems. Review suggested postings and VAT split, or book all ready entries in one click.',
  'Du har lesetilgang til dette regnskapet. Du kan forhåndsvise synkroniserte oppgjør, men ikke bokføre bilag.':
    'You have read-only access to these books. You can preview synced settlements, but cannot book vouchers.',
  'Venter på bokføring': 'Waiting to be booked',
  'Trenger gjennomsyn': 'Needs review',
  'Alle oppgjør': 'All settlements',
  'Filtrer etter tilkobling': 'Filter by connection',
  'Alle tilkoblinger': 'All connections',
  'Synkroniser nå': 'Sync now',
  'Bokfør alle klare': 'Book all ready',
  'Administrer tilkoblinger →': 'Manage connections →',
  'Ingen nettbutikk, betalingsformidler eller kassasystem er koblet til ennå. Koble til Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp eller egen webhook gratis (0 kr) under Tilkoblinger.':
    'No webshop, payment provider, or POS system is connected yet. Connect Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, or a custom webhook for free (NOK 0) under Connections.',
  'Ingen oppgjør passer valgt filter.': 'No settlements match the selected filter.',

  // --- /bank/ PDF statement import (GAP-P1) ---
  'Avstem bankbevegelser mot bilag og fakturaer, eller importer kontoutskrift (camt.053, CSV eller PDF).':
    'Reconcile bank transactions against vouchers and invoices, or import a bank statement (camt.053, CSV, or PDF).',
  'Last opp camt.053, CSV eller PDF fra nettbanken':
    'Upload camt.053, CSV, or PDF from online banking',
  'Fil fra nettbanken (camt.053, CSV eller PDF)':
    'File from online banking (camt.053, CSV, or PDF)',
  'Velg camt.053-, CSV- eller PDF-fil fra nettbanken, eller dra den hit':
    'Choose a camt.053, CSV, or PDF file from online banking, or drag it here',
  'ISO 20022 XML (.xml), CSV (.csv) eller PDF (.pdf) · Klikk for å velge fil':
    'ISO 20022 XML (.xml), CSV (.csv), or PDF (.pdf) · Click to choose a file',
  'Last opp PDF-kontoutskrift': 'Upload PDF bank statement',
  'Støtter digitale kontoutskrifter i PDF-format fra norske banker. Forhåndsvis og kontroller linjene før du importerer.':
    'Supports digital PDF bank statements from Norwegian banks. Preview and verify the lines before importing.',
  'Velg PDF-fil': 'Choose PDF file',
  'Ingen PDF-fil valgt': 'No PDF file selected',
  'Forhåndsvis PDF': 'Preview PDF',
  Lesemetode: 'Extraction method',
  'KI-assistert tolkning:': 'AI-assisted extraction:',
  'PDF-oppsettet kunne ikke leses helt ut deterministisk uten avvik. Kontroller datoer, fortegn og beløp i tabellen under før du importerer.':
    'The PDF layout could not be read deterministically without discrepancies. Check dates, signs, and amounts in the table below before importing.',
  'før du importerer PDF-filen.': 'before importing the PDF file.',
  'Ta med': 'Include',
  'Importer fra PDF': 'Import from PDF',

  // --- /verdipapirer/ brokerage CSV import (GAP-P11) ---
  'Importer CSV fra megler': 'Import CSV from broker',
  'Last opp handelshistorikk (CSV eller TSV) fra Nordnet eller annen aksjemegler. Kjøp, salg og utbytte forhåndsvises først med duplikatsjekk og kildeskattkobling før noe bokføres i':
    'Upload trade history (CSV or TSV) from Nordnet or another broker. Buys, sells, and dividends are previewed with duplicate detection and withholding-tax pairing before anything is posted to',
  'Velg CSV-fil': 'Choose CSV file',
  'Ingen fil valgt': 'No file selected',
  'Forhåndsvis CSV': 'Preview CSV',
  'Forhåndsvisning av megler-CSV': 'Broker CSV preview',
  'Nye verdipapirer som ikke er registrert ennå': 'New securities not yet registered',
  'Opprett manglende verdipapirer automatisk ved import (kontroller fritaksmetoden og kontokode over)':
    'Automatically create missing securities on import (check exemption method and account code above)',
  'Megler- eller bankkonto': 'Brokerage or bank account',
  'Kostprismetode ved salg': 'Cost basis method for sales',
  Verdipapir: 'Security',
  'Kurtasje / kildeskatt': 'Commission / withholding tax',
  'Importer valgte transaksjoner': 'Import selected transactions',
};

const PATTERNS: readonly PatternRule[] = [
  // --- /bank/ dynamic patterns ---
  {
    pattern: /^Avstemt mot (\d+) bilag: (.+)$/,
    replace: 'Reconciled against $1 vouchers: $2',
  },
  {
    pattern: /^Ført fra denne linjen som bilag (.+)$/,
    replace: 'Posted from this line as voucher $1',
  },
  {
    pattern: /^Avstemt mot bilag (.+)$/,
    replace: 'Reconciled against voucher $1',
  },
  {
    pattern: /^(Trolig|Mulig): bilag ([^,]+), ([^,]+), (.+)$/,
    replace: (_m, conf, no, date, desc) =>
      `${conf === 'Trolig' ? 'Likely' : 'Possible'}: voucher ${no}, ${date}, ${desc}`,
  },
  {
    pattern: /^Beløp, dato og retning kommer fra banken: (.+), (.+)\.$/,
    replace: 'Amount, date, and direction come from the bank: $1, $2.',
  },
  {
    pattern: /^Før som innbetaling på faktura (.+)$/,
    replace: 'Post as incoming payment for invoice $1',
  },
  {
    pattern: /^(Trolig|Mulig) leverandørfaktura: nr\. (.+) fra (.+), forfall (.+), utestående (.+)$/,
    replace: (_m, conf, no, supplier, due, out) =>
      `${conf === 'Trolig' ? 'Likely' : 'Possible'} supplier invoice: no. ${no} from ${supplier}, due ${due}, outstanding ${out}`,
  },
  {
    pattern: /^Før som betaling av leverandørfaktura (.+)$/,
    replace: 'Post as payment of supplier invoice $1',
  },
  {
    pattern: /^KID-en hører til faktura (.*?) til (.+?)\.(.*)$/,
    replace: (_m, no, buyer, rest) => {
      const base = `The KID belongs to invoice ${no} for ${buyer}.`;
      const tail = rest.trim();
      if (!tail) return base;
      if (tail === 'Den er ikke betalt.') return `${base} It is unpaid.`;
      const partial = /^Den er delvis betalt, og det står (.+) igjen\.$/.exec(tail);
      if (partial) return `${base} It is partially paid, with ${partial[1]} remaining.`;
      if (tail.startsWith('Den er betalt fra før.')) {
        return `${base} It is already paid. If this is that payment, confirm the voucher it was posted to.`;
      }
      if (tail.startsWith('Den er kreditert,')) {
        return `${base} It has been credited, so the customer owes nothing on it.`;
      }
      if (tail.startsWith('Den er tapsført')) {
        return `${base} It was written off as a bad debt. Reverse the write-off if the customer paid anyway.`;
      }
      return `${base} ${tail}`;
    },
  },
  {
    pattern: /^(\d+) uavstemte linjer har regelforslag klare til bekreftelse\.$/,
    replace: '$1 unreconciled lines have rule suggestions ready for confirmation.',
  },
  {
    pattern: /^Bokførte (\d+) banklinjer etter bankreglene\.$/,
    replace: 'Posted $1 bank lines using bank rules.',
  },
  {
    pattern: /^Rediger «(.+)»$/,
    replace: 'Edit "$1"',
  },
  {
    pattern: /^La til (\d+) standardregler(?: \((\d+) fantes fra før\))?\.$/,
    replace: (_m, added, skipped) =>
      skipped ? `Added ${added} default rules (${skipped} already existed).` : `Added ${added} default rules.`,
  },
  {
    pattern: /^(Opprettet|Oppdaterte) bankregelen «(.+)»\.$/,
    replace: (_m, verb, name) => `${verb === 'Opprettet' ? 'Created' : 'Updated'} bank rule "${name}".`,
  },
  {
    pattern: /^Prioritet (\d+)$/,
    replace: 'Priority $1',
  },
  {
    pattern: /^Foreslår: (.+)$/,
    replace: (_m, rest) => {
      const tr = rest
        .replace(/ · mva-kode (\S+)/g, ' · VAT code $1')
        .replace(/ · mal «(.+?)»/g, ' · template "$1"');
      return `Suggests: ${tr}`;
    },
  },
  {
    pattern: /^«(.+?)» · mva-kode (\S+)( · .+)?$/,
    replace: (_m, desc, code, rest) => `"${desc}" · VAT code ${code}${rest ?? ''}`,
  },
  {
    pattern: /^(Inn på konto|Ut fra konto|Inn og ut) · (.+)$/,
    replace: (_m, dir, rest) => {
      const enDir = RULE_DIR_EN[dir] ?? dir;
      const enRest = rest
        .split(' · ')
        .map((part) => {
          const t = /^tekst inneholder «(.+?)»$/.exec(part);
          if (t) return `text contains "${t[1]}"`;
          const c = /^motpart inneholder «(.+?)»$/.exec(part);
          if (c) return `counterparty contains "${c[1]}"`;
          const b = /^beløp (.+?) til (.+)$/.exec(part);
          if (b) return `amount ${b[1]} to ${b[2]}`;
          const mn = /^minst (.+)$/.exec(part);
          if (mn) return `at least ${mn[1]}`;
          const mx = /^høyst (.+)$/.exec(part);
          if (mx) return `at most ${mx[1]}`;
          return part;
        })
        .join(' · ');
      return `${enDir} · ${enRest}`;
    },
  },
  {
    pattern: /^(.+?) · konto (\S+)( · .+)?$/,
    replace: (_m, dt, acc, rest) => `${translateDateSegment(dt)} · account ${acc}${rest ?? ''}`,
  },
  {
    pattern: /^(.+?) · ([A-Z]{3}) · (Bokført .+|Disponibel .+|Sist synkronisert .+)$/,
    replace: (_m, acct, ccy, rest) => {
      const enRest = rest
        .split(' · ')
        .map((part) => {
          if (part.startsWith('Bokført ')) return `Booked ${part.slice(8)}`;
          if (part.startsWith('Disponibel ')) return `Available ${part.slice(11)}`;
          if (part.startsWith('Sist synkronisert ')) {
            return `Last synced ${translateDateSegment(part.slice(18))}`;
          }
          return part;
        })
        .join(' · ');
      return `${acct} · ${ccy} · ${enRest}`;
    },
  },
  {
    pattern: /^(.+) \(valgfritt\)$/,
    replace: (_m, label) => {
      const map: Record<string, string> = {
        Avdeling: 'Department',
        Prosjekt: 'Project',
        Ansatt: 'Employee',
      };
      return `${map[label] ?? label} (optional)`;
    },
  },
  {
    pattern: /^Banklinjen ble koblet til (\d+) bilag\.$/,
    replace: 'The bank line was linked to $1 vouchers.',
  },
  {
    pattern: /^Bilag ([^:]+): (.+)$/,
    replace: 'Voucher $1: $2',
  },
  {
    pattern: /^(.+) \((\d+) stk\.\)$/,
    replace: '$1 ($2 pcs)',
  },
  {
    pattern:
      /^Importert: (\d+) nye bevegelser(?:, (\d+) fantes fra før)?\.(?: (\d+) som banken ikke har bokført ennå, ble utelatt\.)?$/,
    replace: (_m, added, known, unbooked) => {
      let out = `Imported: ${added} new transactions`;
      out += known ? `, ${known} already existed.` : '.';
      if (unbooked) out += ` ${unbooked} not yet booked by the bank were skipped.`;
      return out;
    },
  },
  {
    pattern: /^Utestående (.+?) · forfall (.+)$/,
    replace: 'Outstanding $1 · due $2',
  },
  {
    pattern: /^Utestående (.+?) · dato (.+)$/,
    replace: 'Outstanding $1 · date $2',
  },
  {
    pattern: /^Utestående (.+)$/,
    replace: 'Outstanding $1',
  },
  {
    pattern: /^Faktura (.+) – (.+)$/,
    replace: 'Invoice $1 – $2',
  },
  {
    pattern: /^Kreditnota (.+) – (.+)$/,
    replace: 'Credit note $1 – $2',
  },
  {
    pattern: /^Leverandørfaktura (.+) – (.+)$/,
    replace: 'Supplier invoice $1 – $2',
  },
  {
    pattern: /^Fullført PSD2-betaling til (.+)$/,
    replace: 'Completed PSD2 payment to $1',
  },
  {
    pattern: /^Belastet (.+)$/,
    replace: 'Debited $1',
  },
  {
    pattern: /^Kurs (.+)$/,
    replace: 'Rate $1',
  },
  {
    pattern: /^Bokførte PSD2-betalingen som bilag (.+)\.$/,
    replace: 'Posted the PSD2 payment as voucher $1.',
  },
  {
    pattern:
      /^Synkroniserte (\d+) kontoer: (\d+) nye bevegelser(?:, (\d+) fantes fra før)?\.(?: (\d+) KID-treff mot åpne kundefakturaer\.)?(?: (\d+) kontoer kunne ikke synkroniseres\.)?$/,
    replace: (_m, synced, added, known, kidMatches, failed) => {
      let out = `Synced ${synced} accounts: ${added} new transactions`;
      out += known ? `, ${known} already existed.` : '.';
      if (kidMatches) out += ` ${kidMatches} KID matches against open customer invoices.`;
      if (failed) out += ` ${failed} accounts could not be synced.`;
      return out;
    },
  },
  {
    pattern: /^Disp\. (.+)$/,
    replace: 'Avail. $1',
  },
  {
    pattern: /^Hentet (.+)$/,
    replace: (_m, ts) => `Fetched ${translateDateSegment(ts)}`,
  },
  {
    pattern: /^Live PSD2: (.+)$/,
    replace: 'Live PSD2: $1',
  },
  {
    pattern: /^Bokførte betalingen som bilag (.+)\. Banklinjen ble avstemt automatisk\.$/,
    replace: 'Posted the payment as voucher $1. The bank line was reconciled automatically.',
  },
  {
    pattern: /^Bokførte betalingen som bilag (.+)\.$/,
    replace: 'Posted the payment as voucher $1.',
  },

  // --- /betalinger/ dynamic patterns ---
  {
    pattern: /^(\d+) valgte leverandørfakturaer: (.+)$/,
    replace: '$1 selected supplier invoices: $2',
  },
  {
    pattern: /^(\d+) valgte banklinjer: (.+)$/,
    replace: '$1 selected bank lines: $2',
  },
  {
    pattern: /^Betalingsbunt (.+) opprettet med (\d+) betalinger \((.+)\)\.$/,
    replace: 'Payment batch $1 created with $2 payments ($3).',
  },
  {
    pattern: /^Betalingsbunt (.+) er godkjent\.$/,
    replace: 'Payment batch $1 has been approved.',
  },
  {
    pattern: /^pain\.001-fil for (.+) lastet ned\.$/,
    replace: 'pain.001 file for $1 downloaded.',
  },
  {
    pattern: /^Bankstatus \(pain\.002\) oppdatert for (.+)\.$/,
    replace: 'Bank status (pain.002) updated for $1.',
  },
  {
    pattern: /^Bankmelding \(([^)]*)\): (.+)$/,
    replace: 'Bank message ($1): $2',
  },
  {
    pattern: /^Vis (\d+) betalingslinjer$/,
    replace: 'Show $1 payment lines',
  },
  {
    pattern: /^Fra konto (.+) · Forfall (.+) · (\d+) linjer · Sum (.+)$/,
    replace: 'From account $1 · Due $2 · $3 lines · Total $4',
  },
  {
    pattern: /^Importerte (\d+) betalinger \((\d+) treff på åpne fakturaer\)\.$/,
    replace: 'Imported $1 payments ($2 matches on open invoices).',
  },
  {
    pattern: /^(\d+) linjer · (\d+) fakturatreff · (\d+) bokført · Sum (.+)$/,
    replace: '$1 lines · $2 invoice matches · $3 posted · Total $4',
  },
  {
    pattern: /^Bokfør alle treff \((\d+)\)$/,
    replace: 'Post all matches ($1)',
  },
  {
    pattern: /^Bokførte (\d+) fakturainnbetalinger \((.+)\)\.$/,
    replace: 'Posted $1 invoice payments ($2).',
  },
  {
    pattern: /^Oppdaterte kobling for (.+) til konto (.+) \((.+)\)\.$/,
    replace: 'Updated mapping for $1 to account $2 ($3).',
  },
  {
    pattern: /^Hovedbokskonto for (.+)$/,
    replace: 'GL account for $1',
  },
  {
    pattern: /^Valuta for (.+)$/,
    replace: 'Currency for $1',
  },
  {
    pattern: /^Bilag (.+) \((.+)\) er avstemt mot (\d+) banklinjer\.$/,
    replace: 'Voucher $1 ($2) has been reconciled against $3 bank lines.',
  },
  {
    pattern: /^Miljøvariabler: (.+)$/,
    replace: 'Environment variables: $1',
  },
  {
    pattern: /^Gyldighet (\d+) dager(?: · (\d+) dager igjen)?(?: · ZTL: (.+))?$/,
    replace: (_m, days, left, ztl) =>
      `Valid for ${days} days${left ? ` · ${left} days left` : ''}${ztl ? ` · ZTL: ${ztl}` : ''}`,
  },
  {
    pattern: /^(.+?) · Faktura (.+?) · Forfall (.+?) · Konto (.+)$/,
    replace: (_m, sup, invNo, due, acct) =>
      `${sup} · Invoice ${invNo} · Due ${translateDateSegment(due)} · Account ${acct === 'mangler kontonummer' ? 'missing account number' : acct}`,
  },
  {
    pattern: /^Standard: (.+)$/,
    replace: 'Default: $1',
  },
  {
    pattern: /^(\d{4}-\d{2}): Nettolønn (.+?) \+ skattetrekk (.+)$/,
    replace: '$1: Net salary $2 + withholding tax $3',
  },
  {
    pattern:
      /^(Leverandørfaktura|Nettolønn|Forskuddstrekk \(Skatteetaten\)|Merverdiavgift|Skatt|Manuell betaling) til (.+?) \((.+?)\) · (.+?) · (.+)$/,
    replace: (_m, kind, name, acct, amt, ref) =>
      `${ITEM_KIND_EN[kind] ?? kind} to ${name} (${acct}) · ${amt} · ${ref === 'uten melding' ? 'no message' : ref}`,
  },
  {
    pattern: /^Faktura (.+?) · (.+?)(?: \(gjenstår (.+?)\))?$/,
    replace: (_m, num, buyer, rem) =>
      `Invoice ${num} · ${buyer}${rem ? ` (remaining ${rem})` : ''}`,
  },
  {
    pattern: /^(.+?) Skann QR-koden under med bankappen\.$/,
    replace: (_m, prefix) => `${translateScaPrefix(prefix)} Scan the QR code below with your bank app.`,
  },
  {
    pattern: /^(.+?) Åpner bankens godkjenningsside …$/,
    replace: (_m, prefix) => `${translateScaPrefix(prefix)} Opening the bank approval page …`,
  },
  {
    pattern: /^(.+?) · (Signert|Venter på signering)$/,
    replace: (_m, name, st) => `${name} · ${st === 'Signert' ? 'Signed' : 'Awaiting signature'}`,
  },
  {
    pattern: /^Produkter: (.+?)( · .+)?$/,
    replace: (_m, prods, rest) => {
      if (!rest) return `Products: ${prods}`;
      const trRest = rest
        .split(' · ')
        .map((part) => {
          if (part === 'Kurv ikke støttet') return 'Basket not supported';
          const maxB = /^Maks kurv: (\d+)$/.exec(part);
          if (maxB) return `Max basket: ${maxB[1]}`;
          const hist = /^Historikk: (\d+) mnd$/.exec(part);
          if (hist) return `History: ${hist[1]} mos`;
          return part;
        })
        .join(' · ');
      return `Products: ${prods}${trRest}`;
    },
  },
  {
    pattern:
      /^(?:(?:Bokført: |Disponibel: )[^·]+ · )*(?:Koblet til bankkonto [^·]+|Ikke registrert under Selskapet ennå)(?: · Sist synkronisert [^·]+)?$/,
    replace: (full) =>
      full
        .split(' · ')
        .map((part) => {
          if (part.startsWith('Bokført: ')) return `Booked: ${part.slice(9)}`;
          if (part.startsWith('Disponibel: ')) return `Available: ${part.slice(12)}`;
          if (part.startsWith('Koblet til bankkonto ')) {
            return `Linked to bank account ${part.slice(21)}`;
          }
          if (part === 'Ikke registrert under Selskapet ennå') {
            return 'Not registered under Company yet';
          }
          if (part.startsWith('Sist synkronisert ')) {
            return `Last synced ${translateDateSegment(part.slice(18))}`;
          }
          return part;
        })
        .join(' · '),
  },
  {
    pattern: /^(.+?) · (\d+) linjer · (.+?) \((.+?)\)$/,
    replace: (_m, ref, count, amt, dt) =>
      `${ref} · ${count} ${count === '1' ? 'line' : 'lines'} · ${amt} (${translateDateSegment(dt)})`,
  },
  {
    pattern: /^(.+?) \(([^)]+)\) · (.+?) · Forfall (.+?)( · .+)?$/,
    replace: (_m, name, acct, amt, due, rest) =>
      `${name} (${acct}) · ${amt} · Due ${translateDateSegment(due)}${rest ?? ''}`,
  },
  {
    pattern: /^Bindende kurs utløper om (.+)$/,
    replace: 'Binding rate expires in $1',
  },
  {
    pattern: /^Velg betaling til (.+) for godkjenning$/,
    replace: 'Select payment to $1 for approval',
  },
  {
    pattern: /^(Utland \/ valuta|Lønnsutbetaling|Innenlandsbetaling) · (.+?) · (.+)$/,
    replace: (_m, kind, name, amt) => `${PSD2_KIND_EN[kind] ?? kind} · ${name} · ${amt}`,
  },
  {
    pattern: /^Til (.+?) · Forfall (.+?)( · .+)?$/,
    replace: (_m, dest, due, rest) => {
      const trRest = rest ? rest.replace(/ · Kurv (\S+)/g, ' · Basket $1') : '';
      return `To ${dest} · Due ${translateDateSegment(due)}${trRest}`;
    },
  },
  {
    pattern: /^(Termin \(FWD\)|SPOT) · (.+)$/,
    replace: (_m, kind, rest) => {
      const enKind = kind === 'Termin (FWD)' ? 'Forward (FWD)' : 'SPOT';
      const enRest = rest
        .replace(/\bKurs: /g, 'Rate: ')
        .replace(/\bBelastning: /g, 'Debit: ');
      return `${enKind} · ${enRest}`;
    },
  },
  {
    pattern: /^Samtykkestatus: (.+?)\.(?: Fant (\d+) konto\(er\)\.)?$/,
    replace: (_m, st, count) =>
      `Consent status: ${st}.${count ? ` Found ${count} account(s).` : ''}`,
  },
  {
    pattern: /^Sanntidssaldo oppdatert: bokført (.+?), disponibel (.+)\.$/,
    replace: 'Real-time balance updated: booked $1, available $2.',
  },
  {
    pattern:
      /^Synkronisert \((.+?)–(.+?)\): (\d+) nye bevegelser lagt til i Bankavstemming, (\d+) fantes fra før(?:, (\d+) ikke bokført ennå)?\.$/,
    replace: (_m, fromD, toD, added, known, skipped) =>
      `Synced (${fromD}–${toD}): ${added} new transactions added to Bank reconciliation, ${known} already existed${skipped ? `, ${skipped} not yet booked` : ''}.`,
  },
  {
    pattern:
      /^(\d+) betaling\(er\) opprettet og klare for BankID-godkjenning; (\d+) feilet \(se detaljer under\)\.$/,
    replace: '$1 payment(s) created and ready for BankID approval; $2 failed (see details below).',
  },
  {
    pattern: /^(\d+) betaling\(er\) opprettet i banken og klare for BankID-godkjenning under\.$/,
    replace: '$1 payment(s) created in the bank and ready for BankID approval below.',
  },
  {
    pattern: /^(.+?) Opprett banksamtykke i seksjonen «Banksamtykke \(BankID\)» over\.$/,
    replace: '$1 Create a bank consent in the "Bank consent (BankID)" section above.',
  },
  {
    pattern: /^Status fra banken: (.+)\.$/,
    replace: (_m, st) => `Status from bank: ${PSD2_STATUS_EN[st] ?? st}.`,
  },
  {
    pattern: /^Kansellering behandlet \((.+?)\)\. Status: (.+)\.$/,
    replace: (_m, reqSt, st) =>
      `Cancellation processed (${reqSt}). Status: ${PSD2_STATUS_EN[st] ?? st}.`,
  },
  {
    pattern: /^Samtykke opprettet\. Fortsett i nettbanken via (.+)\.$/,
    replace: 'Consent created. Continue in online banking via $1.',
  },
  {
    pattern:
      /^Selskapsformen (.+?) støttes ikke av ZTL for automatisk bankkobling \(PSD2\) i Norge\. Støttede selskapsformer: (.+?)\. Du kan fortsatt bruke manuell camt\.053, OCR\/camt\.054 og pain\.001\.$/,
    replace:
      'The legal form $1 is not supported by ZTL for automatic bank connection (PSD2) in Norway. Supported company types: $2. You can still use manual camt.053, OCR/camt.054, and pain.001.',
  },
  {
    pattern:
      /^ZTL-abonnementet er avsluttet for selskapet\. (\d+) banksamtykke\(r\) ble tilbakekalt\.$/,
    replace: 'The ZTL subscription has been cancelled for this company. $1 bank consent(s) revoked.',
  },
  {
    pattern:
      /^Synkroniserte (\d+) konto\(er\): (\d+) nye bevegelser \((\d+) fantes fra før\)(?:, (\d+) KID-treff mot åpne fakturaer)?(?:, (\d+) hoppet over)?(?:, (\d+) feilet)?\.$/,
    replace: (_m, synced, added, known, kid, skipped, failed) =>
      `Synced ${synced} account(s): ${added} new transactions (${known} already existed)${kid ? `, ${kid} KID matches against open invoices` : ''}${skipped ? `, ${skipped} skipped` : ''}${failed ? `, ${failed} failed` : ''}.`,
  },
  {
    pattern: /^Bankkonto (.+?) ble registrert i selskapet \(hovedbokskonto (.+?)\)\.$/,
    replace: 'Bank account $1 was registered in the company (GL account $2).',
  },
  {
    pattern: /^Bankkonto (.+?) ble koblet til eksisterende konto i selskapet\.$/,
    replace: 'Bank account $1 was linked to an existing account in the company.',
  },
  {
    pattern: /^Betalingsbevis arkivert i dokumentarkivet \((.+?)\)\.$/,
    replace: 'Payment proof archived in the document archive ($1).',
  },
  {
    pattern: /^Bilag (.+)$/,
    replace: 'Voucher $1',
  },
  // --- /likviditet/ PSD2 live bank patterns ---
  {
    pattern: /^(\d+) (?:tilkoblet|tilkoblede) bankkonto(?:er)? · Oppdatert (.+)$/,
    replace: (_m, n, dt) =>
      `${n} connected bank ${n === '1' ? 'account' : 'accounts'} · Updated ${dt}`,
  },
  {
    pattern: /^(\d+) (?:tilkoblet|tilkoblede) bankkonto(?:er)?$/,
    replace: (_m, n) => `${n} connected bank ${n === '1' ? 'account' : 'accounts'}`,
  },
  {
    pattern: /^Saldo fra banken · Hovedbok: (.+)$/,
    replace: 'Balance from the bank · General ledger: $1',
  },

  // --- /budsjett/ dynamic patterns ---
  {
    pattern: /^(.+) \((inntekt|kostnad|eiendel|EK\/gjeld)\)$/,
    replace: (_m, label, side) => `${label} (${BUDGET_SIDE_EN[side] ?? side})`,
  },
  {
    pattern: /^(.+) \(inaktiv\)$/,
    replace: '$1 (inactive)',
  },
  {
    pattern:
      /^(Januar|Februar|Mars|April|Mai|Juni|Juli|August|September|Oktober|November|Desember) for konto (.+)$/,
    replace: (_m, mon, acc) => `${NB_MONTH_LOWER_TO_EN[mon.toLowerCase()] ?? mon} for account ${acc}`,
  },
  {
    pattern: /^(\d{4}) \(lagret\)$/,
    replace: '$1 (saved)',
  },
  {
    pattern: /^Budsjett (\d{4})$/,
    replace: 'Budget $1',
  },
  {
    pattern: /^Budsjettlinjer for (\d{4}) \((.+)\)$/,
    replace: 'Budget lines for $1 ($2)',
  },
  {
    pattern: /^Budsjettlinjer for (\d{4})$/,
    replace: 'Budget lines for $1',
  },
  {
    pattern: /^Årsbeløp for konto (.+)$/,
    replace: 'Annual amount for account $1',
  },
  {
    pattern: /^Fjern konto (.+)$/,
    replace: 'Remove account $1',
  },
  {
    pattern: /^Ugyldig saldo på konto (.+)\. Bruk tall, for eksempel 250 000\.$/,
    replace: 'Invalid balance on account $1. Use numbers, e.g. 250,000.',
  },
  {
    pattern: /^Ugyldig årsbeløp på konto (.+)\. Bruk tall, for eksempel 120 000\.$/,
    replace: 'Invalid annual amount on account $1. Use numbers, e.g. 120,000.',
  },
  {
    pattern: /^Ugyldig beløp i (.+) på konto (.+)\.$/,
    replace: (_m, mon, acc) => {
      const enMon = NB_MONTH_LOWER_TO_EN[mon.toLowerCase()] ?? (mon === 'måneden' ? 'the month' : mon);
      return `Invalid amount in ${enMon} on account ${acc}.`;
    },
  },
  {
    pattern: /^Avvik hittil: (.+)$/,
    replace: 'YTD variance: $1',
  },
  {
    pattern: /^Budsjett hittil: (.+) · Årsbudsjett: (.+)$/,
    replace: 'YTD budget: $1 · Annual budget: $2',
  },
  {
    pattern: /^(.+) \((Resultat|Balanse|Likviditet)(.*?)\) – tall hittil i år gjelder januar til og med (\S+) (\d{4})\.$/,
    replace: (_m, scen, kind, rest, mon, yr) => {
      const enScen = scen === 'Hovedbudsjett' ? 'Main budget' : scen;
      const enKind = NB_BUDGET_KIND_TO_EN[kind] ?? kind;
      const enMon = NB_MONTH_LOWER_TO_EN[mon.toLowerCase()] ?? mon;
      return `${enScen} (${enKind}${rest}) – year-to-date figures cover January through ${enMon} ${yr}.`;
    },
  },
  {
    pattern: /^Standardkontoen (.+) ligger allerede i budsjettet\.$/,
    replace: 'Default account $1 is already in the budget.',
  },
  {
    pattern: /^Budsjettet for (\d{4}) \((.+)\) er fylt ut fra (\d{4}) \((.+)\)\.$/,
    replace: (_m, yr, scen, prior, pct) =>
      `Budget for ${yr} (${scen === 'Hovedbudsjett' ? 'Main budget' : scen}) has been populated from ${prior} (${pct}).`,
  },
  {
    pattern: /^Budsjettet for (\d{4}) \((.+)\) er lagret\.$/,
    replace: (_m, yr, scen) =>
      `Budget for ${yr} (${scen === 'Hovedbudsjett' ? 'Main budget' : scen}) has been saved.`,
  },
  {
    pattern: /^Budsjettet «(.+)» for (\d{4}) er slettet\.$/,
    replace: (_m, scen, yr) =>
      `Budget "${scen === 'Hovedbudsjett' ? 'Main budget' : scen}" for ${yr} has been deleted.`,
  },

  // --- /firmakort/ dynamic patterns ---
  {
    pattern: /^(.+?) · Originalbeløp: (.+)$/,
    replace: '$1 · Original amount: $2',
  },
  {
    pattern: /^Originalbeløp: (.+)$/,
    replace: 'Original amount: $1',
  },
  {
    pattern: /^(\d+) av (\d+) kort aktive$/,
    replace: '$1 of $2 cards active',
  },
  {
    pattern: /^Transaksjonen er bokført som bilag (.+) i journal (.+)\.$/,
    replace: 'The transaction was posted as voucher $1 in journal $2.',
  },
  {
    pattern: /^Bilaget er reversert \((.+)\) og transaksjonen er tilbake i uavstemt\.$/,
    replace: 'Voucher reversed ($1) and transaction returned to unreconciled.',
  },
  {
    pattern: /^Firmakort «(.+)» er registrert\.$/,
    replace: 'Corporate card "$1" has been registered.',
  },
  {
    pattern: /^Valgt fil: (.+)$/,
    replace: 'Selected file: $1',
  },
  {
    pattern: /^Importerte (\d+) nye transaksjoner \((\d+) duplikater hoppet over, gjenkjent som (.+)\)\.$/,
    replace: 'Imported $1 new transactions ($2 duplicates skipped, detected as $3).',
  },
  {
    pattern:
      /^Kortoppgjør bokført som bilag (.+) \(Debet (.+) \/ Kredit (.+)\)\. Gjenstående kortgjeld: (.+)\.$/,
    replace: 'Card settlement posted as voucher $1 (Debit $2 / Credit $3). Remaining card liability: $4.',
  },

  // --- /laan/ dynamic patterns ---
  {
    pattern: /^Nedbetalingsplan \((.+), (\d+) terminer\)$/,
    replace: (_m, rep, count) =>
      `Amortisation schedule (${NB_REPAYMENT_TO_EN[rep] ?? rep}, ${count} instalments)`,
  },
  {
    pattern: /^Sum avdrag: (.+)$/,
    replace: 'Total principal: $1',
  },
  {
    pattern: /^Sum renter: (.+)$/,
    replace: 'Total interest: $1',
  },
  {
    pattern: /^Sum gebyr: (.+)$/,
    replace: 'Total fees: $1',
  },
  {
    pattern: /^Totalt å betale: (.+)$/,
    replace: 'Total payable: $1',
  },
  {
    pattern: /^Konto (\d+)$/,
    replace: 'Account $1',
  },
  {
    pattern: /^Rentekonto (\d+)$/,
    replace: 'Interest account $1',
  },
  {
    pattern: /^Rente (.+)$/,
    replace: 'Interest $1',
  },
  {
    pattern: /^(.+) \/ (\d+) mnd$/,
    replace: '$1 / $2 mos',
  },
  {
    pattern: /^Lånet «(.+)» ble slettet\.$/,
    replace: 'Loan "$1" was deleted.',
  },
  {
    pattern: /^Lånet «(.+)» ble oppdatert\.$/,
    replace: 'Loan "$1" was updated.',
  },
  {
    pattern: /^Startdato (.+) · Første forfall (.+)$/,
    replace: 'Start date $1 · First due date $2',
  },
  {
    pattern: /^Startdato (.+)$/,
    replace: 'Start date $1',
  },
  {
    pattern: /^Utvid lånet «(.+)» \(konto (.+)\)$/,
    replace: 'Expand loan "$1" (account $2)',
  },
  {
    pattern: /^Bokfør nedbetaling på «(.+)»$/,
    replace: 'Post repayment on "$1"',
  },
  {
    pattern: /^Bokfør renter eller gebyr på «(.+)»$/,
    replace: 'Post interest or fees on "$1"',
  },
  {
    pattern: /^Utvidelse av lån bokført som bilag (.+) i journalen LAAN\.$/,
    replace: 'Loan expansion posted as voucher $1 in journal LAAN.',
  },
  {
    pattern: /^Nedbetaling bokført som bilag (.+) i journalen LAAN\.$/,
    replace: 'Repayment posted as voucher $1 in journal LAAN.',
  },
  {
    pattern: /^Renter og gebyr bokført som bilag (.+) i journalen LAAN\.$/,
    replace: 'Interest and fees posted as voucher $1 in journal LAAN.',
  },
  {
    pattern: /^Rediger lånet «(.+)»$/,
    replace: 'Edit loan "$1"',
  },
  {
    pattern: /^Reverser aktive bilag og slett lånet «(.+)»$/,
    replace: 'Reverse active vouchers and delete loan "$1"',
  },
  {
    pattern: /^Slett lånet «(.+)»$/,
    replace: 'Delete loan "$1"',
  },
  {
    pattern: /^Lånet «(.+)» ble slettet, og 1 bilag ble reversert \((.+)\)\.$/,
    replace: 'Loan "$1" was deleted, and 1 voucher was reversed ($2).',
  },
  {
    pattern: /^Lånet «(.+)» ble slettet, og (\d+) bilag ble reversert \((.+)\)\.$/,
    replace: 'Loan "$1" was deleted, and $2 vouchers were reversed ($3).',
  },
  {
    pattern:
      /^(\d{2}\.\d{2}\.\d{4}) · (Utbetaling|Utvidelse|Termin|Ekstra avdrag|Renter og gebyr|Renter \(lagt til lån\)|Påløpte renter \(2960\)) · (.+)$/,
    replace: (_m, datePart, kind, rest) =>
      `${datePart} · ${NB_LOAN_EVENT_TO_EN[kind] ?? kind} · ${rest}`,
  },
  {
    pattern: /^Bokfør låneutbetaling \((.+) mot konto (.+)\)$/,
    replace: 'Post loan drawdown ($1 against account $2)',
  },
  {
    pattern: /^Låneutbetaling bokført som bilag (.+) i journalen LAAN\.$/,
    replace: 'Loan drawdown posted as voucher $1 in journal LAAN.',
  },
  {
    pattern: /^Bokfør termin nr\. (\d+) \(forhåndsutfylt fra nedbetalingsplanen\)$/,
    replace: 'Post instalment no. $1 (pre-filled from amortisation schedule)',
  },
  {
    pattern: /^Avdrag \(konto (.+)\)$/,
    replace: 'Principal (account $1)',
  },
  {
    pattern: /^Terminbetaling bokført som bilag (.+) i journalen LAAN\.$/,
    replace: 'Instalment payment posted as voucher $1 in journal LAAN.',
  },
  {
    pattern: /^Reverser utbytteavsetning \((Ordinært utbytte|Tilleggsutbytte|Ekstraordinært utbytte) (\d{4})\)$/,
    replace: (_m, kind, yr) =>
      `Reverse dividend provision (${NB_DIVIDEND_KIND_TO_EN[kind] ?? kind} ${yr})`,
  },
  {
    pattern: /^Reverser utbytteutbetaling \((.+)\)$/,
    replace: 'Reverse dividend payout ($1)',
  },
  {
    pattern: /^Reverser (.+) \((.+)\)$/,
    replace: 'Reverse $1 ($2)',
  },
  {
    pattern: /^Hendelsen ble reversert med bilag (.+)\.$/,
    replace: 'The event was reversed with voucher $1.',
  },
  {
    pattern: /^Vedtatt (.+)$/,
    replace: 'Resolved $1',
  },
  {
    pattern: /^Avsetning: (.+)$/,
    replace: 'Provision: $1',
  },
  {
    pattern: /^Utbytteavsetningen ble reversert med bilag (.+)\.$/,
    replace: 'The dividend provision was reversed with voucher $1.',
  },
  {
    pattern: /^Bokfør avsetning til utbytte \((.+): Debet 8920 \/ Kredit 2800\)$/,
    replace: 'Post dividend provision ($1: Debit 8920 / Credit 2800)',
  },
  {
    pattern: /^Utbytteavsetning bokført som bilag (.+) i journalen LAAN\.$/,
    replace: 'Dividend provision posted as voucher $1 in journal LAAN.',
  },
  {
    pattern: /^Bokfør utbetaling av utbytte \(gjenstående (.+)\)$/,
    replace: 'Post dividend payout (remaining $1)',
  },
  {
    pattern: /^Utbytteutbetaling bokført som bilag (.+) i journalen LAAN\.$/,
    replace: 'Dividend payout posted as voucher $1 in journal LAAN.',
  },
  {
    pattern: /^Utbytteutbetalingen ble reversert med bilag (.+)\.$/,
    replace: 'The dividend payout was reversed with voucher $1.',
  },
  {
    pattern: /^(Ordinært utbytte|Tilleggsutbytte|Ekstraordinært utbytte) (\d{4})$/,
    replace: (_m, kind, yr) => `${NB_DIVIDEND_KIND_TO_EN[kind] ?? kind} ${yr}`,
  },
  {
    pattern: /^(.+) \(opprettes automatisk\)$/,
    replace: '$1 (created automatically)',
  },

  // --- /likviditet/ dynamic patterns ---
  {
    pattern: /^Per (.+) \(netto (.+)\)$/,
    replace: 'As of $1 (net $2)',
  },
  {
    pattern: /^Per (\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})$/,
    replace: 'As of $1',
  },
  {
    pattern: /^Forventet (\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})$/,
    replace: 'Expected $1',
  },
  {
    pattern: /^Ut: (.+) · (\d+) bevegelse(r?)$/,
    replace: (_m, out, count) =>
      `Out: ${out} · ${count} ${count === '1' ? 'movement' : 'movements'}`,
  },
  {
    pattern: /^Forfalte poster \((\d+)\)$/,
    replace: 'Overdue items ($1)',
  },
  {
    pattern: /^Inn til gode: (.+) · Ut å betale: (.+)$/,
    replace: 'Overdue receivables: $1 · Overdue payables: $2',
  },
  {
    pattern: /^Inn til gode: (.+)$/,
    replace: 'Overdue receivables: $1',
  },
  {
    pattern: /^Ut å betale: (.+)$/,
    replace: 'Overdue payables: $1',
  },
  {
    pattern: /^(\d+) forventede bevegelse(r?) mellom (.+) og (.+)\.$/,
    replace: (_m, count, _r, d1, d2) =>
      `${count} expected ${count === '1' ? 'movement' : 'movements'} between ${d1} and ${d2}.`,
  },
  {
    pattern: /^Viser (\d+) av (\d+) bevegelser for valgt kategori\.$/,
    replace: 'Showing $1 of $2 movements for the selected category.',
  },
  {
    pattern: /^Periode: (.+) til (.+) \((\d+) dager\)\.$/,
    replace: 'Period: $1 to $2 ($3 days).',
  },
  {
    pattern: /^Utgående saldo fra (.+) til (.+), med utgangspunkt i (.+)\.$/,
    replace: 'Closing balance from $1 to $2, starting from $3.',
  },
  {
    pattern: /^Laveste saldo (.+?) \((.+?)\)\. Du har også forfalte poster å følge opp\.$/,
    replace: (_m, bal, dt) =>
      `Lowest balance ${bal} (${translateDateSegment(dt)}). You also have overdue items to follow up.`,
  },
  {
    pattern: /^Laveste saldo i perioden: (.+?) \((.+?)\)\.$/,
    replace: (_m, bal, dt) =>
      `Lowest balance in the period: ${bal} (${translateDateSegment(dt)}).`,
  },
  {
    pattern: /^Laveste saldo: (.+) \((.+)\)$/,
    replace: 'Lowest balance: $1 ($2)',
  },
  {
    pattern: /^Forventet sluttsaldo: (.+)$/,
    replace: 'Projected closing balance: $1',
  },
  {
    pattern: /^Forventet sluttsaldo (.+): (.+)\.$/,
    replace: 'Projected closing balance $1: $2.',
  },

  // --- /oppgjor/ dynamic patterns ---
  {
    pattern: /^Kode (\d+) \((.+)\)$/,
    replace: 'Code $1 ($2)',
  },
  {
    pattern: /^Kode (\d+)$/,
    replace: 'Code $1',
  },
  {
    pattern: /^Forhåndsvisning: (.+)$/,
    replace: 'Preview: $1',
  },
  {
    pattern: /^Oppgjørsdato (.+) \| Referanse (.+) \| (\d+) transaksjonsrader \((.+)\)$/,
    replace: (_m, dt, ref, count, ccy) =>
      `Settlement date ${translateDateSegment(dt)} | Reference ${ref === 'uten referanse' ? 'no reference' : ref} | ${count} transaction rows (${ccy})`,
  },
  {
    pattern:
      /^Avvik mellom beregnet netto utbetaling og rapportert beløp i filen: (.+)\. Kontroller filen før bokføring\.$/,
    replace:
      'Discrepancy between calculated net payout and reported amount in the file: $1. Review the file before posting.',
  },
  {
    pattern: /^Konto (\d+) opprettes automatisk i kontoplanen ved bokføring\.$/,
    replace: 'Account $1 will be created automatically in the chart of accounts on posting.',
  },
  {
    pattern: /^Vis leste transaksjonslinjer fra CSV \((\d+) rader\)$/,
    replace: 'Show parsed CSV transaction rows ($1 rows)',
  },
  {
    pattern: /^(Betalingsoppgjøret|Dagsoppgjøret) er bokført som bilag (.+)$/,
    replace: (_m, kind, no) =>
      `${kind === 'Betalingsoppgjøret' ? 'The payment settlement' : 'The daily settlement'} has been posted as voucher ${no}`,
  },
  {
    pattern: /^Dato (.+) \| Journal (.+) \| Sum (.+) \((\d+) linjer\)$/,
    replace: 'Date $1 | Journal $2 | Total $3 ($4 lines)',
  },
  {
    pattern: /^Standard \((\d+)\)$/,
    replace: 'Default ($1)',
  },
  {
    pattern: /^Manko (.+) føres til debet på konto 7790 \(mva-kode 0\)\.$/,
    replace: 'Shortage of $1 is posted to debit on account 7790 (VAT code 0).',
  },
  {
    pattern: /^Overskudd (.+) føres til kredit på konto 3900 \(mva-kode 0\)\.$/,
    replace: 'Overage of $1 is posted to credit on account 3900 (VAT code 0).',
  },
  {
    pattern: /^Oppgjørsdato (.+) \| Z-nr (.+) \| Journal BILAG$/,
    replace: 'Settlement date $1 | Z-no. $2 | Journal BILAG',
  },
  {
    pattern: /^Oppgjørsdato (.+) \| Journal BILAG$/,
    replace: 'Settlement date $1 | Journal BILAG',
  },
  {
    pattern: /^Kassamanko \((\d+)\)$/,
    replace: 'Cash shortage ($1)',
  },
  {
    pattern: /^Kassaoverskudd \((\d+)\)$/,
    replace: 'Cash overage ($1)',
  },

  // --- /verdipapirer/ dynamic patterns ---
  {
    pattern: /^3 %-regel: (.+)$/,
    replace: '3% rule: $1',
  },
  {
    pattern: /^Forskjell: (.+)$/,
    replace: 'Difference: $1',
  },
  {
    pattern: /^Rediger (.+)$/,
    replace: 'Edit $1',
  },
  {
    pattern: /^Org\.nr\. (.+)$/,
    replace: 'Org. no. $1',
  },

  // --- /betalinger/ PSD2 fee accrual & consent dynamic patterns ---
  {
    pattern: /^Påløpt ufakturert: (.+) av (.+) \(eks\. mva\)$/,
    replace: 'Accrued unbilled: $1 of $2 (excl. VAT)',
  },
  {
    pattern: /^(.+) igjen til fakturering$/,
    replace: '$1 remaining until invoicing',
  },
  {
    pattern:
      /^(\d+) innenlands betalinger · (\d+) lønnstransaksjoner · (\d+) utenlandsbetalinger · Tidligere fakturert: (.+) eks\. mva$/,
    replace:
      '$1 domestic payments · $2 salary transactions · $3 international payments · Previously invoiced: $4 excl. VAT',
  },
  {
    pattern: /^Gebyravtale godkjent (.+) \(versjon ([^)]+)\)(.*)\.$/,
    replace: 'Fee agreement accepted $1 (version $2)$3.',
  },
  {
    pattern:
      /^Jeg bekrefter at jeg har fullmakt til å binde selskapet, og godtar at gjennomførte bankbetalinger via PSD2 faktureres med (.+) per innenlands betaling, (.+) per innenlands lønnstransaksjon og (.+) for utenlandsbetaling \(eks\. mva\), samlet månedlig når beløpet når (.+)\.$/,
    replace:
      'I confirm I am authorised to bind the company and agree that completed PSD2 bank payments are billed at $1 per domestic payment, $2 per domestic salary transaction, and $3 for international payments (excl. VAT), invoiced monthly once accrued fees reach $4.',
  },
  {
    pattern:
      /^Pris: (.+) eks\. mva per gjennomført innenlands betaling \(fakturert månedlig ved (.+?)\)\.$/,
    replace: 'Price: $1 excl. VAT per completed domestic payment (invoiced monthly at $2).',
  },
  {
    pattern:
      /^Pris: (.+) per gjennomført utenlandsbetaling \(kun bankens eventuelle valutakurs\/gebyr gjelder\)\.$/,
    replace:
      'Price: $1 per completed international payment (only any bank FX rate/fees apply).',
  },
  {
    pattern:
      /^Pris: (.+) eks\. mva per gjennomført innenlands lønnstransaksjon og (.+) for utenlandsk lønn\.$/,
    replace:
      'Price: $1 excl. VAT per completed domestic salary transaction and $2 for international payroll.',
  },
  {
    pattern:
      /^Pris per gjennomført betaling i bunten: (.+) innenlands, (.+) utland \(eks\. mva, fakturert månedlig ved (.+?)\)\.$/,
    replace:
      'Price per completed payment in the batch: $1 domestic, $2 international (excl. VAT, invoiced monthly at $3).',
  },
];

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
