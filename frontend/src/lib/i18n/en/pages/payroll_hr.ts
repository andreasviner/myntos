/**
 * English translation bundle for Payroll, A-melding, Travel & Mileage,
 * Time & Projects, Timesheets, Holiday & Absence, Shifts & Capacity, and HR:
 *   `/lonn/`, `/amelding/`, `/min-lonn/`, `/reise/`, `/timer/`,
 *   `/timelister/`, `/fravaer/`, `/vaktplan/`, `/hr/`.
 */

import type { PatternRule, TranslationBundle } from '../../types';

const NB_MONTH_NAMES: Record<string, string> = {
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

const NB_MONTH_SHORT: Record<string, string> = {
  jan: 'Jan',
  feb: 'Feb',
  mar: 'Mar',
  apr: 'Apr',
  mai: 'May',
  jun: 'Jun',
  jul: 'Jul',
  aug: 'Aug',
  sep: 'Sep',
  okt: 'Oct',
  nov: 'Nov',
  des: 'Dec',
};

const NB_WEEKDAY_SHORT: Record<string, string> = {
  Man: 'Mon',
  Tir: 'Tue',
  Ons: 'Wed',
  Tor: 'Thu',
  Fre: 'Fri',
  Lør: 'Sat',
  Søn: 'Sun',
};

const ABSENCE_KINDS_EN: Record<string, string> = {
  Ferie: 'Holiday',
  ferie: 'holiday',
  Egenmelding: 'Self-certified sick leave',
  egenmelding: 'self-certified sick leave',
  Sykemelding: 'Doctor-certified sick leave',
  sykemelding: 'doctor-certified sick leave',
  'Omsorgsdager (sykt barn)': 'Care days (sick child)',
  'omsorgsdager (sykt barn)': 'care days (sick child)',
  Foreldrepermisjon: 'Parental leave',
  foreldrepermisjon: 'parental leave',
  'Ulønnet permisjon': 'Unpaid leave',
  'ulønnet permisjon': 'unpaid leave',
  Avspasering: 'Time off in lieu',
  avspasering: 'time off in lieu',
};

const YTELSE_EN: Record<string, string> = {
  Sykepenger: 'Sick pay',
  Foreldrepenger: 'Parental benefit',
  Svangerskapspenger: 'Pregnancy benefit',
  Pleiepenger: 'Care allowance',
  'Pleiepenger i livets sluttfase': 'Care allowance at end of life',
  Opplæringspenger: 'Training allowance',
  Omsorgspenger: 'Care benefit',
};

const IM_STATUS_EN: Record<string, string> = {
  Utkast: 'Draft',
  Klar: 'Ready',
  'Sendt manuelt': 'Submitted manually',
  'Sendt til NAV': 'Sent to NAV',
  'Godkjent av NAV': 'Approved by NAV',
  'Avvist av NAV': 'Rejected by NAV',
};

const CONTRACT_TYPES_EN: Record<string, string> = {
  'Fast ansettelse': 'Permanent employment',
  'Midlertidig ansettelse': 'Temporary employment',
  'Ekstrahjelp / deltid': 'Part-time / casual',
  Tilkallingsvikar: 'On-call substitute',
  Styreverv: 'Board appointment',
};

const DIETT_LABELS_EN: Record<string, string> = {
  'Dagsreise 6 til 12 timer': 'Day trip 6 to 12 hours',
  'Dagsreise over 12 timer': 'Day trip over 12 hours',
  'Overnatting på hotell (uten måltider)': 'Overnight at hotel (without meals)',
  'Overnatting på hybel uten kokemulighet / pensjonat / brakke':
    'Overnight in lodging without cooking facilities / guesthouse / barracks',
  'Overnatting på hybel med kokemulighet eller privat':
    'Overnight in lodging with cooking facilities or private',
  'Langtransportsjåfør (døgn)': 'Long-haul driver (per 24 h)',
};

const RUN_SUMMARY_LABELS_EN: Record<string, string> = {
  Bruttolønn: 'Gross salary',
  Forskuddstrekk: 'Withholding tax',
  Nettolønn: 'Net pay',
  AGA: "Employer's NIC (AGA)",
  'Feriepenger avsatt': 'Holiday pay accrued',
  OTP: 'OTP',
  'Reise / utlegg': 'Travel / expenses',
  Naturalytelser: 'Benefits in kind',
  'Faste trekk': 'Fixed deductions',
};

const AGA_ZONES_EN: Record<string, string> = {
  'Sone 1 (14,1 %)': 'Zone 1 (14.1%)',
  'Sone 1a (10,6 % inntil 850 000 kr fribeløp, deretter 14,1 %)':
    'Zone 1a (10.6% up to NOK 850,000 allowance, then 14.1%)',
  'Sone 2 (10,6 %)': 'Zone 2 (10.6%)',
  'Sone 3 (6,4 %)': 'Zone 3 (6.4%)',
  'Sone 4 (5,1 %)': 'Zone 4 (5.1%)',
  'Sone 4a (7,9 %, primærnæring 5,1 %)': 'Zone 4a (7.9%, primary industries 5.1%)',
  'Sone 5 (0,0 %, Nord-Troms og Finnmark)': 'Zone 5 (0.0%, Nord-Troms & Finnmark)',
};

function translatePeriod(raw: string): string {
  const m =
    /^(Januar|Februar|Mars|April|Mai|Juni|Juli|August|September|Oktober|November|Desember)\s+(\d{4})(.*)$/i.exec(
      raw.trim(),
    );
  if (!m) return raw;
  const enMonth = NB_MONTH_NAMES[m[1].toLowerCase()] ?? m[1];
  let rest = m[3] ?? '';
  rest = rest
    .replace('erstatningsmelding', 'replacement submission')
    .replace('Feriepengeoppgjør', 'Holiday pay settlement')
    .replace('Halv skatt', 'Half tax');
  return `${enMonth} ${m[2]}${rest}`;
}

const INCOME_DESC_EN: Record<string, string> = {
  Fastlønn: 'Fixed salary',
  Timelønn: 'Hourly wage',
  Overtidsgodtgjørelse: 'Overtime pay',
  Bonus: 'Bonus',
  Provisjon: 'Commission',
  'Annen trekkpliktig lønn': 'Other taxable pay',
  'Trekk i lønn for ferie': 'Holiday pay deduction',
  Feriepenger: 'Holiday pay',
  'Kilometergodtgjørelse bil': 'Car mileage allowance',
  'Diett med overnatting': 'Per diem with overnight stay',
  'Diett uten overnatting': 'Per diem without overnight stay',
  'Ulegitimert nattillegg': 'Unreceipted overnight allowance',
  'Elektronisk kommunikasjon (EKOM)': 'Electronic communications (EKOM)',
  Firmabil: 'Company car',
  'Skattepliktig del av forsikring': 'Taxable insurance benefit',
  'Fri bolig': 'Free housing benefit',
  'Styrehonorar / godtgjørelse i verv': 'Board fee / office remuneration',
  'Honorar / frilanser / provisjon': 'Fee / freelancer / commission',
};

const MEAL_EN: Record<string, string> = {
  frokost: 'breakfast',
  lunsj: 'lunch',
  middag: 'dinner',
};

function translateDateSegment(text: string): string {
  return text.replace(
    /\b(\d{1,2})\.\s+(jan|feb|mar|apr|mai|jun|jul|aug|sep|okt|nov|des)\.?\s+(\d{4})\b/gi,
    (_m, d, mon, y) => `${d} ${NB_MONTH_SHORT[mon.toLowerCase()] ?? mon} ${y}`,
  );
}

function decDot(num: string): string {
  return num.replace(',', '.');
}

const EXACT: Record<string, string> = {
  // --- Context-specific overrides for shared terms ---
  Oppgave: 'Task',
  Inntekter: 'Income',
  Fase: 'Phase',
  Post: 'Item',
  'Filtrer prosjektregnskap etter år': 'Filter project ledger by year',
  'Resultat per konto (bokført)': 'Profit and loss by account (posted)',
  'Åpne bilagsjournal →': 'Open voucher journal →',

  // =========================================================================
  // /amelding/: A-melding & reconciliation
  // =========================================================================
  'A-melding | Myntos': 'A-melding & reconciliation | Myntos',
  'A-melding og avstemming': 'A-melding & reconciliation',
  'Tilbake til lønn': 'Back to payroll',
  'Send månedlig a-melding (A02) innen den 5., hent A03-tilbakemelding, avstem A07 og last ned årlig sammenstillingsoppgave.':
    'Submit the monthly A-melding (A02) by the 5th, retrieve A03 receipts, reconcile A07, and download annual employee income statements.',
  'Betaling til Skatteetaten (7694 05 24802)':
    'Payment to Skatteetaten (7694 05 24802)',
  'Har du allerede levert a-melding utenfor Myntos?':
    'Already submitted A-melding outside Myntos?',
  'Hent tidligere måneder direkte fra Skatteetaten (A07), last opp a-melding som PDF, JSON eller XML fra Altinn, eller merk måneder manuelt under.':
    'Fetch earlier months directly from Skatteetaten (A07), upload an A-melding as PDF, JSON, or XML from Altinn, or mark months manually below.',
  'Hent fra Skatteetaten eller last opp PDF': 'Fetch from Skatteetaten or upload PDF',
  'Marker måned manuelt': 'Mark month manually',
  'Henter a-meldingsoversikt …': 'Loading A-melding overview …',
  'Forhåndsvis og send a-melding': 'Preview and submit A-melding',
  'Bygges fra bokførte lønnskjøringer og aktive arbeidsforhold for valgt måned. Forskuddstrekk rapporteres med negativt fortegn etter Skatteetatens spesifikasjon.':
    'Built from posted payroll runs and active employments for the selected month. Withholding tax is reported with a negative sign per Skatteetaten specifications.',
  'Forhåndsvis periode': 'Preview period',
  'Opplysningspliktig / virksomhet': 'Reporting entity / sub-unit',
  'Sum bruttolønn': 'Total gross salary',
  'Sum forskuddstrekk': 'Total withholding tax',
  'Sum arbeidsgiveravgift': "Total employer's NIC (AGA)",
  'Forventet forfall forskuddstrekk': 'Expected withholding tax due date',
  'Forventet forfall AGA': "Expected employer's NIC (AGA) due date",
  Inntektsmottaker: 'Income recipient',
  Arbeidsforhold: 'Employment',
  'Ingen aktive arbeidsforhold eller bokførte lønnskjøringer for valgt måned.':
    'No active employments or posted payroll runs for the selected month.',
  'Last ned A02 XML': 'Download A02 XML',
  'Send a-melding til Skatteetaten': 'Submit A-melding to Skatteetaten',
  'Perioden er endret. Klikk «Forhåndsvis periode» for å kontrollere tallene før du sender.':
    'Period changed. Click "Preview period" to review the figures before submitting.',
  'For å sende direkte til Skatteetaten må selskapet ha godkjent Altinn-systembruker med tilgang til «A-melding» under':
    'To submit directly to Skatteetaten, the company needs an approved Altinn system user with access to "A-melding" under',
  '. Du kan alltid laste ned A02 XML og levere manuelt.':
    '. You can always download the A02 XML and submit it manually.',
  'Valgt måned er allerede registrert som sendt fra et annet program. Angre merkingen under hvis du vil sende en erstatningsmelding fra Myntos.':
    'The selected month is already recorded as submitted from another program. Withdraw the mark below if you want to submit a replacement A-melding from Myntos.',
  'Innsendte a-meldinger og betalingsinformasjon (A03)':
    'Submitted A-meldinger and payment information (A03)',
  'Oppdater status for å hente A03-tilbakemelding fra Skatteetaten med KID-nummer og forfallsdatoer for forskuddstrekk og arbeidsgiveravgift. Måneder sendt fra et annet program eller bekreftet via A07 vises også her og rydder opp på Frister.':
    "Refresh status to fetch the A03 receipt from Skatteetaten with KID references and due dates for withholding tax and employer's NIC (AGA). Months submitted from another program or confirmed via A07 also appear here and clear Deadlines.",
  'Marker som sendt fra annet program': 'Mark as submitted from another program',
  'Bruk dette for tidligere måneder som allerede er sendt fra et annet lønnssystem eller direkte i Altinn. Ingenting sendes til Skatteetaten, og du kan angre merkingen senere.':
    'Use this for previous months already submitted from another payroll program or directly in Altinn. Nothing is sent to Skatteetaten, and you can withdraw the mark later.',
  'Innsendt dato': 'Submission date',
  'F.eks. Fiken, Tripletex eller Altinn': 'E.g. Fiken, Tripletex, or Altinn',
  'Lagre merking': 'Save mark',
  'Ingen a-meldinger er sendt fra Myntos ennå.':
    'No A-meldinger have been submitted from Myntos yet.',
  'Har du levert tidligere måneder fra et annet program? Hent A07 under for å bekrefte dem automatisk, eller merk dem manuelt over.':
    'Have you submitted earlier months from another program? Fetch A07 below to confirm them automatically, or mark them manually above.',
  'A07 dokumenterer hva som er innrapportert til Skatteetaten. Betaling av forskuddstrekk (2600) og arbeidsgiveravgift (2770) dokumenteres i':
    "A07 documents what was reported to Skatteetaten. Payment of withholding tax (2600) and employer's NIC (2770) is documented in",
  'og under': 'and under',
  'Avstemming mot regnskapet (A07)': 'Reconciliation against the ledger (A07)',
  'Sammenligner innrapporterte tall mot bokførte føringer i journalen LONN (konto 5000, 2600 og 2770) ned til hvert øre.':
    'Compares reported figures against posted entries in journal LONN (accounts 5000, 2600, and 2770) down to the øre.',
  'Fra mnd': 'From month',
  'Til mnd': 'To month',
  'Vis avstemming': 'Show reconciliation',
  'Hent A07 fra Skatteetaten': 'Fetch A07 from Skatteetaten',
  'Regnskapskonto (LONN)': 'Ledger account (LONN)',
  Innrapportert: 'Reported',
  'Bokført i regnskapet': 'Posted in ledger',
  'Importer ansatte og arbeidsforhold fra Altinn (A07)':
    'Import employees and employments from Altinn (A07)',
  'Importer a-melding og ansatte fra Altinn (A07 / PDF)':
    'Import A-melding and employees from Altinn (A07 / PDF)',
  'Hent ansatte, arbeidsforhold med eksakt arbeidsforhold-ID, underenhet og AGA-sone direkte fra Skatteetaten eller ved å laste opp en A07-fil (JSON eller XML) fra Altinn. Importen oppretter ikke lønnskjøring eller lønnsslipp og bokfører ingenting i regnskapet.':
    'Import employees, employments with exact employment IDs, sub-unit number, and AGA zone directly from Skatteetaten or by uploading an A07 file (JSON or XML) from Altinn. The import does not create a payroll run or payslip and posts nothing to the ledger.',
  'Hent ansatte, arbeidsforhold, underenhet og bekreftede måneder direkte fra Skatteetaten (A07), eller last opp en a-melding eller A07-fil (PDF, JSON eller XML) fra Altinn. Importen oppretter ikke lønnskjøring eller lønnsslipp og bokfører ingenting i regnskapet.':
    'Fetch employees, employments, sub-unit number, and confirmed months directly from Skatteetaten (A07), or upload an A-melding or A07 file (PDF, JSON, or XML) from Altinn. The import does not create a payroll run or payslip and posts nothing to the ledger.',
  'Kilde for A07-import': 'Source for A07 import',
  'Hent direkte fra Skatteetaten (A07)': 'Fetch directly from Skatteetaten (A07)',
  'Last opp A07-fil fra Altinn (JSON eller XML)': 'Upload A07 file from Altinn (JSON or XML)',
  'Last opp fil fra Altinn (PDF, JSON eller XML)':
    'Upload file from Altinn (PDF, JSON, or XML)',
  'Forhåndsvis import': 'Preview import',
  'Direkte henting krever godkjent Altinn-systembruker med tilgang til «A-melding avstemmingsinformasjon (A07)» under':
    'Direct fetching requires an approved Altinn system user with access to "A-melding avstemmingsinformasjon (A07)" under',
  '. Du kan laste opp en A07-fil fra Altinn uten systembruker.':
    '. You can upload an A07 file from Altinn without a system user.',
  'A07-fil fra Altinn (JSON eller XML)': 'A07 file from Altinn (JSON or XML)',
  'A-melding eller A07-fil fra Altinn (PDF, JSON eller XML)':
    'A-melding or A07 file from Altinn (PDF, JSON, or XML)',
  'Periode i A07': 'Period in A07',
  'Ikke oppgitt i filen': 'Not specified in file',
  'Underenhet / AGA-sone': 'Sub-unit / AGA zone',
  'Innrapportert bruttolønn (A07)': 'Reported gross salary (A07)',
  'Innrapportert forskuddstrekk (A07)': 'Reported withholding tax (A07)',
  'Innrapportert AGA (A07)': "Reported employer's NIC (A07)",
  'Innrapportert brutto': 'Reported gross',
  'Innrapportert trekk': 'Reported tax',
  'A07-importen oppretter bare ansatte, arbeidsforhold og lønnsinnstillinger. Tallene over bokføres ikke som lønnskjøring eller lønnsslipp. Historiske regnskapstall fra tidligere program importeres under':
    'The A07 import only creates employees, employments, and payroll settings. The figures above are not posted as a payroll run or payslip. Historical accounting figures from previous software are imported under',
  'Tidligere program': 'Previous software',
  '(SAF-T) eller': '(SAF-T) or',
  'Lagre også A07-tallene som avstemmingsgrunnlag under «Avstemming mot regnskapet (A07)» (bokfører ingenting)':
    'Also save the A07 figures as reconciliation baseline under "Reconciliation against the ledger (A07)" (posts nothing to the ledger)',
  'Importer fra A07': 'Import from A07',
  'Avbryt forhåndsvisning': 'Cancel preview',
  'Gå til ansatte og lønn →': 'Go to employees and payroll →',
  'Ingen endring': 'No change',
  Ny: 'New',
  Eksisterer: 'Exists',
  'Ugyldig fnr': 'Invalid national ID',
  'Ingen arbeidsforhold': 'No employments',
  'Velg en A07-fil (JSON eller XML) før du forhåndsviser.':
    'Select an A07 file (JSON or XML) before previewing.',
  'Velg en a-melding- eller A07-fil (PDF, JSON eller XML) før du forhåndsviser.':
    'Select an A-melding or A07 file (PDF, JSON, or XML) before previewing.',
  'Henter A07 fra Skatteetaten …': 'Fetching A07 from Skatteetaten …',
  'Leser A07-filen …': 'Reading the A07 file …',
  'Leser filen …': 'Reading the file …',
  'Importerer fra A07 …': 'Importing from A07 …',
  'Import fullført fra PDF: bekreftede måneder og A07-avstemmingsgrunnlaget er lagret.':
    'Import complete from PDF: confirmed months and the A07 reconciliation baseline have been saved.',
  'Import fullført fra PDF.': 'Import complete from PDF.',
  'PDF-importen registrerer bekreftede måneder og sumtall til avstemming. For å importere ansatte og arbeidsforhold-ID automatisk, bruk «Hent direkte fra Skatteetaten (A07)» eller last opp A07 som JSON eller XML.':
    'PDF import records confirmed months and summary totals for reconciliation. To import employees and employment IDs automatically, use "Fetch directly from Skatteetaten (A07)" or upload A07 as JSON or XML.',
  'Klarte ikke å forhåndsvise A07-importen.': 'Could not preview the A07 import.',
  'Klarte ikke å gjennomføre A07-importen.': 'Could not complete the A07 import.',
  'Sammenstillingsoppgave til ansatte': 'Annual income statement for employees',
  'Lovpålagt årsoppgave til hver ansatt (skatteforvaltningsloven § 7-12), med frist 1. februar året etter. PDF-ene inneholder aldri fødselsnummer.':
    'Statutory annual summary for each employee (Tax Administration Act § 7-12), due 1 February the following year. PDFs never include national ID numbers.',
  'Vis årsoversikt': 'Show annual overview',
  Måneder: 'Months',
  Feriepengegrunnlag: 'Holiday pay basis',
  'Ingen bokførte lønnskjøringer for valgt inntektsår.':
    'No posted payroll runs for the selected income year.',

  // Dynamic strings for /amelding/ & lib/amelding.ts
  '5000 Lønn til ansatte': '5000 Employee salaries',
  '2600 Forskuddstrekk': '2600 Withholding tax',
  '2770 Skyldig arbeidsgiveravgift': "2770 Employer's NIC payable",
  'Ingen utbetaling i perioden': 'No payment in this period',
  '0 kr (kun arbeidsforhold)': 'NOK 0 (employment only)',
  'Venter på A03': 'Awaiting A03',
  'Oppdater status (A03)': 'Refresh status (A03)',
  'Godkjent (A03)': 'Accepted (A03)',
  'Bekreftet i A07': 'Confirmed in A07',
  'Sendt fra et annet program': 'Submitted from another program',
  'Merking angret': 'Mark withdrawn',
  'Angre merking': 'Withdraw mark',
  'Angre merking av a-melding': 'Withdraw A-melding mark',
  'Ble denne a-meldingen sendt til Skatteetaten?':
    'Was this A-melding submitted to Skatteetaten?',
  'Ja, den ble sendt': 'Yes, it was submitted',
  'Nei, den ble ikke sendt til Skatteetaten': 'No, it was not submitted to Skatteetaten',
  'Meldings-ID fra Skatteetaten': 'Meldings-ID from Skatteetaten',
  'F.eks. fra A07 eller Altinn': 'E.g. from A07 or Altinn',
  'Meldings-ID er fylt ut fra registreringen. Kontroller at den stemmer med Skatteetaten.':
    'Meldings-ID was pre-filled from the record. Verify that it matches Skatteetaten.',
  'Skatteetaten legger sammen flere opprinnelige a-meldinger for samme måned. Når du oppgir meldings-ID fra den forrige innsendingen, sender Myntos neste a-melding som erstatningsmelding slik at ingenting rapporteres dobbelt.':
    'Skatteetaten adds multiple original A-meldinger for the same month together. When you enter the meldings-ID from the previous filing, Myntos sends the next A-melding as a replacement so nothing is double-reported.',
  'Merkingen blir angret som feilregistrert, og du kan deretter sende en ny a-melding for måneden fra Myntos.':
    'The mark will be withdrawn as entered by mistake, and you can then submit a new A-melding for the month from Myntos.',
  'Bekreftet levert hos Skatteetaten via A07.': 'Confirmed delivered to Skatteetaten via A07.',
  'Registrert som sendt fra et annet program.': 'Recorded as submitted from another program.',
  'Bekreftet via A07 fra Skatteetaten': 'Confirmed via A07 from Skatteetaten',
  'Oppgi innsendingsdato før du lagrer merkingen.':
    'Enter a submission date before saving the mark.',
  'Klarte ikke å lagre merkingen.': 'Could not save the mark.',
  'Klarte ikke å angre merkingen.': 'Could not withdraw the mark.',
  'Sendt (venter på A03)': 'Submitted (awaiting A03)',
  'Avvist av Skatteetaten': 'Rejected by Skatteetaten',
  'Innsending feilet': 'Submission failed',
  'Offisiell A07-avstemmingsrapport fra Skatteetaten':
    'Official A07 reconciliation report from Skatteetaten',
  'Godkjente a-meldinger lagret i Myntos (hent A07 for offisiell bekreftelse)':
    'Accepted A-meldinger stored in Myntos (fetch A07 for official confirmation)',
  'Hentet A07 fra Skatteetaten. Tallene stemmer mot regnskapet (0,00 kr avvik).':
    'Fetched A07 from Skatteetaten. Figures match the ledger (NOK 0.00 discrepancy).',
  'Hentet A07 fra Skatteetaten. Se avvikene som er markert under.':
    'Fetched A07 from Skatteetaten. Review the discrepancies highlighted below.',
  'Klarte ikke å hente A03 fra Skatteetaten.':
    'Could not fetch A03 from Skatteetaten.',
  'Klarte ikke å hente A07 fra Skatteetaten.':
    'Could not fetch A07 from Skatteetaten.',
  'Klarte ikke å laste a-meldingssiden.': 'Could not load the A-melding page.',
  'Klarte ikke å laste avstemmingen.': 'Could not load the reconciliation.',
  'Klarte ikke å laste forhåndsvisningen.': 'Could not load the preview.',
  'Klarte ikke å laste sammenstillingsoppgavene.':
    'Could not load the annual income statements.',
  'Klarte ikke å sende a-meldingen.': 'Could not submit the A-melding.',
  Fastlønn: 'Fixed salary',
  Timelønn: 'Hourly wages',
  Overtidsgodtgjørelse: 'Overtime pay',
  Bonus: 'Bonus',
  Provisjon: 'Commission',
  'Annen trekkpliktig lønn': 'Other taxable salary',
  'Trekk i lønn for ferie': 'Holiday salary deduction',
  'Kilometergodtgjørelse bil': 'Mileage allowance (car)',
  'Diett med overnatting': 'Per diem with overnight stay',
  'Diett uten overnatting': 'Per diem without overnight stay',
  'Ulegitimert nattillegg': 'Unsubstantiated overnight allowance',
  Utgiftsgodtgjørelse: 'Expense allowance',
  Kontantytelse: 'Cash benefit',

  // =========================================================================
  // /fravaer/: Holiday & absence
  // =========================================================================
  'NAV-refusjon': 'NAV refund',
  'Gå til lønn': 'Go to payroll',
  'Hold oversikt over feriedager etter ferieloven (25 dager, 31 dager fra fylte 60 år og inntil 12 overførte dager), godkjenn søknader, følg opp sykefravær ved dag 16, uke 4, uke 7 og uke 26, og lag NAV-inntektsmelding basert på siste tre bokførte lønnskjøringer.':
    'Track holiday days under the Norwegian Holiday Act (25 days, 31 days from age 60, and up to 12 carried-over days), approve requests, follow up sick leave at day 16, week 4, week 7, and week 26, and generate NAV income reports from the last three posted payroll runs.',
  'Regler i ferieloven og folketrygdloven som beregnes automatisk':
    'Holiday Act and National Insurance Act rules calculated automatically',
  'Feriedager (ferieloven §§ 5 og 7):': 'Holiday days (Holiday Act §§ 5 & 7):',
  'Ansatte som fyller 60 år i ferieåret eller er eldre får automatisk 31 lovfestede dager, øvrige får 25 dager. Overføring mellom ferieår begrenses til maksimalt 12 arbeidsdager. Norske helligdager og helger trekkes automatisk ut når arbeidsdager beregnes.':
    'Employees turning 60 in the holiday year or older automatically receive 31 statutory days; others receive 25 days. Carry-over between holiday years is capped at 12 working days. Norwegian public holidays and weekends are automatically excluded when counting working days.',
  'Arbeidsgiverperiode og oppfølging (folketrygdloven § 8-19 og aml. § 4-6):':
    'Employer period and follow-up (National Insurance Act § 8-19 & Working Environment Act § 4-6):',
  'De første 16 kalenderdagene av et sykefravær (egenmelding og sykemelding med mindre enn 16 dagers opphold) telles i arbeidsgiverperioden. Dager utover dag 16 kan gjøres om til NAV-refusjonskrav på konto 1579 / 5800 med redusert AGA direkte fra godkjent fravær.':
    "The first 16 calendar days of sick leave (self-certified and doctor-certified with less than 16 days' gap) count toward the employer period. Days beyond day 16 can be converted directly from approved absence into a NAV refund claim on accounts 1579 / 5800 with reduced employer's NIC (AGA).",
  'NAV Inntektsmelding (folketrygdloven § 8-28):':
    'NAV Income Report (National Insurance Act § 8-28):',
  'Månedsinntekten beregnes automatisk som snittet av de tre siste kalendermånedene med bokført lønn, med fallback til fast månedslønn fra arbeidsforholdet når færre enn tre lønnskjøringer er bokført. PDF-en inneholder aldri fødselsnummer.':
    'Monthly income is automatically calculated as the average of the last three calendar months with posted payroll, falling back to fixed monthly salary from the employment record when fewer than three payroll runs are posted. The PDF never includes national ID numbers.',
  'Henter feriesaldo og fravær …': 'Loading holiday balances and absences …',
  'Nøkkeltall for ferie og fravær': 'Holiday and absence key figures',
  'Gjenstående feriedager (': 'Remaining holiday days (',
  'Til godkjenning': 'Pending approval',
  'Aktive sykefravær': 'Active sick leaves',
  'Oppfølgingsfrister nå': 'Follow-up deadlines now',
  'Oppfølgingskalender for sykefravær': 'Sick leave follow-up calendar',
  'Lovpålagte frister ved aktivt sykefravær: arbeidsgiverperiode dag 16, oppfølgingsplan uke 4, dialogmøte 1 uke 7, dialogmøte 2 uke 26 og maksdato sykepenger uke 52.':
    'Statutory deadlines during active sick leave: employer period day 16, follow-up plan week 4, dialogue meeting 1 week 7, dialogue meeting 2 week 26, and sick pay max date week 52.',
  'Ingen aktive sykefravær på valgt dato. Alle lovpålagte oppfølgingsfrister er à jour.':
    'No active sick leaves on the selected date. All statutory follow-up deadlines are up to date.',
  'Feriesaldo per ansatt': 'Holiday balance per employee',
  'Lovfestet kvote beregnes fra fødselsdato (25 dager, 31 dager fra fylte 60 år). Bruk «Endre kvote» for å legge inn overførte dager (maks 12) eller ekstra avtalte dager.':
    'Statutory allowance is calculated from date of birth (25 days, 31 days from age 60). Use "Edit allowance" to enter carried-over days (max 12) or extra agreed days.',
  Ferieår: 'Holiday year',
  Lovfestet: 'Statutory',
  'Overført (maks 12)': 'Carried over (max 12)',
  Ekstra: 'Extra',
  Brukt: 'Used',
  Gjenstående: 'Remaining',
  'Ingen ansatte registrert ennå. Registrer ansatte under':
    'No employees registered yet. Register employees under',
  'for å beregne feriesaldo og registrere fravær.':
    'to calculate holiday balances and record absences.',
  'Oppdater feriekvote og overføring': 'Update holiday allowance and carry-over',
  'Lovfestede feriedager': 'Statutory holiday days',
  'Standard 25 dager (31 for 60+).': 'Default 25 days (31 for age 60+).',
  'Overførte dager fra i fjor (0–12)': 'Carried-over days from last year (0–12)',
  'Maks 12 arbeidsdager etter ferieloven § 7.':
    'Max 12 working days under the Holiday Act § 7.',
  'Ekstra avtalte dager': 'Extra agreed days',
  'Lagre feriekvote': 'Save holiday allowance',
  'Fraværsregistrering og godkjenningskø': 'Absence registration & approval queue',
  'Arbeidsdager ekskluderer helger og norske helligdager automatisk. Overlappende fravær for samme ansatt avvises.':
    'Working days automatically exclude weekends and Norwegian public holidays. Overlapping absences for the same employee are rejected.',
  'Registrer fravær': 'Record absence',
  'Ny fraværsregistrering eller feriesøknad': 'New absence entry or holiday request',
  'Type fravær': 'Absence type',
  'Gradering (%)': 'Grading (%)',
  'F.eks. 50 for 50 % gradert sykemelding.':
    'E.g. 50 for 50% partial sick leave.',
  'Arbeidsdager (valgfritt overstyring)': 'Working days (optional override)',
  Auto: 'Automatic',
  'La stå tom for automatisk norsk helligdagsteller.':
    'Leave blank for automatic Norwegian public holiday calculation.',
  'Status ved lagring': 'Status on save',
  'Søkt (til godkjenning)': 'Requested (pending approval)',
  'Lagre registrering': 'Save entry',
  'Avslå fraværssøknad': 'Reject absence request',
  'Begrunnelse for avslag': 'Reason for rejection',
  'F.eks. bemanningsbehov i valgt uke': 'E.g. staffing needs during the selected week',
  'Bekreft avslag': 'Confirm rejection',
  Kansellert: 'Cancelled',
  Arbeidsdager: 'Working days',
  'Arbeidsgiver / NAV': 'Employer / NAV',
  'Ingen fraværsregistreringer matcher valgte filtre.':
    'No absence records match the selected filters.',
  'NAV Inntektsmelding og sykmelding': 'NAV Income Report and sick notes',
  'Hent sykmeldinger og forespørsler direkte fra NAV, sammenlign mot A-inntekt og send inntektsmelding digitalt. Manuell eksport av XML og PDF fungerer alltid som reserve.':
    'Fetch sick notes and requests directly from NAV, compare against A-inntekt, and submit income reports digitally. Manual XML and PDF export always remain available as fallback.',
  'Direkte NAV-integrasjon er ikke aktivert i denne installasjonen. Manuell eksport av XML og PDF fungerer som vanlig.':
    'Direct NAV integration is not enabled in this installation. Manual XML and PDF export works as usual.',
  'NAV-tilkobling:': 'NAV connection:',
  'For å hente sykmeldinger og sende inntektsmelding direkte til NAV må selskapet godkjenne NAV-tjenestene på Altinn-systembrukeren. Åpne «Avansert: endre tilganger for systembruker» og velg NAV-tjenestene.':
    'To fetch sick notes and submit income reports directly to NAV, the company must approve the NAV services on the Altinn system user. Open "Advanced: edit system user permissions" and select the NAV services.',
  'Oppdater Altinn-tilkobling': 'Update Altinn connection',
  'Virksomhetsnummer (underenhet) er ikke satt ennå. NAV knytter forespørsler og sykmeldinger til underenheten.':
    'Sub-unit organisation number (underenhet) is not set yet. NAV associates requests and sick notes with the sub-unit.',
  'Sett virksomhetsnummer (underenhet) under Lønn':
    'Set sub-unit organisation number under Payroll',
  'Sykmeldinger fra NAV': 'Sick notes from NAV',
  'Digitale sykmeldinger fra NAV kan importeres direkte til fraværslisten og lastes ned som PDF.':
    'Digital sick notes from NAV can be imported directly to the absence list and downloaded as PDF.',
  'Hent sykmeldinger fra NAV': 'Fetch sick notes from NAV',
  Grad: 'Degree',
  'Ingen sykmeldinger hentet fra NAV ennå. Klikk «Hent sykmeldinger fra NAV» for å sjekke etter nye sykmeldinger.':
    'No sick notes fetched from NAV yet. Click "Fetch sick notes from NAV" to check for new sick notes.',
  'Forespørsler om inntektsmelding fra NAV': 'Income report requests from NAV',
  'Hent forespørsler fra NAV og opprett ferdig utfylte utkast med ett klikk.':
    'Fetch requests from NAV and create pre-filled drafts in one click.',
  'Hent forespørsler fra NAV': 'Fetch requests from NAV',
  'Periode / inntektsdato': 'Period / income date',
  'Ingen forespørsler hentet fra NAV ennå. Klikk «Hent forespørsler fra NAV» for å sjekke åpne forespørsler.':
    'No requests fetched from NAV yet. Click "Fetch requests from NAV" to check open requests.',
  'Kontaktperson (valgfritt)': 'Contact person (optional)',
  'Telefon til kontaktperson (valgfritt)': 'Contact phone (optional)',
  'F.eks. 90000000': 'E.g. 90000000',
  'NAV forespørsels-ID (valgfritt)': 'NAV request ID (optional)',
  'UUID fra NAV-forespørsel': 'UUID from NAV request',
  'Utkast og innsendte inntektsmeldinger': 'Drafts and submitted income reports',
  'Ny inntektsmelding': 'New income report',
  'Opprett utkast til NAV-inntektsmelding': 'Create NAV income report draft',
  'Knytt til fravær (valgfritt)': 'Link to absence (optional)',
  Ytelse: 'Benefit',
  'Første fraværsdag': 'First day of absence',
  'Arbeidsgiverperiode fra (valgfritt)': 'Employer period from (optional)',
  'Fylles automatisk ut for sykepenger (16 kalenderdager).':
    'Filled automatically for sick pay (16 calendar days).',
  'Arbeidsgiverperiode til (valgfritt)': 'Employer period to (optional)',
  'Overstyrt månedsinntekt (valgfritt)': 'Overridden monthly income (optional)',
  'Auto § 8-28': 'Automatic § 8-28',
  'Refusjonsbeløp per måned (valgfritt)': 'Monthly refund amount (optional)',
  'Samme som inntekt': 'Same as income',
  'Bortfalt naturalytelse per måned (valgfritt)':
    'Discontinued benefit in kind per month (optional)',
  'Arbeidsgiver krever refusjon fra NAV (forskutterer lønn)':
    'Employer claims refund from NAV (advances salary)',
  'Beregn og opprett utkast': 'Calculate and create draft',
  'Ingen utkast til NAV-inntektsmelding ennå. Klikk «Ny inntektsmelding» for å beregne grunnlag fra bokførte lønnskjøringer.':
    'No NAV income report drafts yet. Click "New income report" to calculate the basis from posted payroll runs.',

  // Dynamic strings for /fravaer/ & lib/fravaer.ts
  Ferie: 'Holiday',
  Egenmelding: 'Self-certified sick leave',
  Sykemelding: 'Doctor-certified sick leave',
  'Omsorgsdager (sykt barn)': 'Care days (sick child)',
  Foreldrepermisjon: 'Parental leave',
  'Ulønnet permisjon': 'Unpaid leave',
  Avspasering: 'Time off in lieu',
  Sykepenger: 'Sick pay',
  Foreldrepenger: 'Parental benefit',
  Svangerskapspenger: 'Pregnancy benefit',
  Pleiepenger: 'Care allowance',
  'Pleiepenger i livets sluttfase': 'Care allowance at end of life',
  Opplæringspenger: 'Training allowance',
  Omsorgspenger: 'Care benefit',
  'Klar for innsending': 'Ready for submission',
  'Sendt manuelt til NAV': 'Submitted manually to NAV',
  'Sendt manuelt': 'Submitted manually',
  'Sendt til NAV': 'Sent to NAV',
  'Godkjent av NAV': 'Approved by NAV',
  'Avvist av NAV': 'Rejected by NAV',
  Besvart: 'Answered',
  Forkastet: 'Discarded',
  'Sykdom i familien': 'Family illness benefits',
  Sykmeldinger: 'Sick notes',
  'Varig lønnsendring': 'Permanent salary change',
  Nyansatt: 'New hire',
  Tariffendring: 'Collective wage adjustment',
  Ferietrekk: 'Holiday deduction',
  'Ny stilling': 'New position',
  'Ny stillingsprosent': 'New FTE percentage',
  Permisjon: 'Leave of absence',
  Permittering: 'Temporary layoff',
  Sykefravær: 'Sick leave',
  Feilregistrert: 'Incorrectly registered',
  'NAV testmiljø': 'NAV test environment',
  'Velg ansatt …': 'Select employee …',
  'Registrer ansatt under Lønn først.': 'Register an employee under Payroll first.',
  Importert: 'Imported',
  'Ny fra NAV': 'New from NAV',
  'Importer til fravær': 'Import to absences',
  'Importerer …': 'Importing …',
  'Henter PDF …': 'Fetching PDF …',
  'Velg hvilken ansatt sykmeldingen gjelder før du importerer.':
    'Select which employee the sick note applies to before importing.',
  'Klarte ikke å importere sykmeldingen.': 'Could not import the sick note.',
  'Klarte ikke å laste ned sykmeldings-PDF.': 'Could not download the sick note PDF.',
  'Utkast opprettet': 'Draft created',
  'Oppretter utkast …': 'Creating draft …',
  'Velg hvilken ansatt forespørselen gjelder før du oppretter utkast.':
    'Select which employee the request applies to before creating a draft.',
  'Klarte ikke å opprette utkast fra NAV-forespørsel.':
    'Could not create draft from NAV request.',
  'NAV A-inntekt (3-måneders grunnlag)': 'NAV A-inntekt (3-month basis)',
  'Kontroller før innsending til NAV': 'Review before submitting to NAV',
  Kontaktperson: 'Contact person',
  'Telefon til kontaktperson': 'Contact phone',
  'Type innsending': 'Submission type',
  Endringsmelding: 'Amendment',
  'Avansert: årsak til avvik fra A-inntekt': 'Advanced: reason for A-inntekt difference',
  'Årsak til endret inntekt (valgfritt)': 'Reason for changed income (optional)',
  'Ingen valgt': 'None selected',
  'Gjelder fra (valgfritt)': 'Effective from (optional)',
  'Periode fra (valgfritt)': 'Period from (optional)',
  'Periode til (valgfritt)': 'Period to (optional)',
  'Bekreft og send til NAV': 'Confirm and submit to NAV',
  'Sender til NAV …': 'Submitting to NAV …',
  'Oppgi telefonnummer til kontaktperson før innsending til NAV.':
    'Enter a contact phone number before submitting to NAV.',
  'Klarte ikke å sende inntektsmelding til NAV.': 'Could not submit the income report to NAV.',
  'Send til NAV': 'Submit to NAV',
  'Send endring til NAV': 'Submit amendment to NAV',
  'Sammenlign med A-inntekt': 'Compare with A-inntekt',
  'Henter A-inntekt …': 'Fetching A-inntekt …',
  'Klarte ikke å hente A-inntekt fra NAV.': 'Could not fetch A-inntekt from NAV.',
  'Oppdaterer status …': 'Refreshing status …',
  'Klarte ikke å oppdatere status fra NAV.': 'Could not refresh status from NAV.',
  'NAV avviste inntektsmeldingen. Kontroller opplysningene og send på nytt.':
    'NAV rejected the income report. Review the details and submit again.',
  'Koble utkastet til en NAV-forespørsel for å sende direkte til NAV, eller last ned XML og PDF manuelt.':
    'Link this draft to a NAV request to submit directly to NAV, or download XML and PDF manually.',
  'Henter fra NAV …': 'Fetching from NAV …',
  'Klarte ikke å hente sykmeldinger fra NAV.': 'Could not fetch sick notes from NAV.',
  'Klarte ikke å hente forespørsler fra NAV.': 'Could not fetch requests from NAV.',
  Klar: 'Ready',
  'Innen 7 dager': 'Within 7 days',
  Kommende: 'Upcoming',
  'Forfalt i går': 'Overdue since yesterday',
  'Frist i dag': 'Due today',
  'Om 1 dag': 'In 1 day',
  'Alle typer': 'All types',
  'Alle ansatte': 'All employees',
  'Endre kvote': 'Edit allowance',
  '60+ (ekstraferie etter ferieloven § 5)': '60+ (extra holiday under Holiday Act § 5)',
  'Lag inntektsmelding': 'Create income report',
  'Opprett NAV-refusjon': 'Create NAV refund',
  Kanseller: 'Cancel',
  'Lagre status': 'Save status',
  'Feriekvoten er oppdatert.': 'Holiday allowance has been updated.',
  'Registreringen ble slettet.': 'The record has been deleted.',
  'Fraværet ble kansellert.': 'The absence has been cancelled.',
  'Fraværssøknaden ble avslått.': 'The absence request has been rejected.',
  'Ingen (fyll inn første fraværsdag manuelt)':
    'None (enter first day of absence manually)',
  'Ingen refusjon (NAV utbetaler direkte)':
    'No refund (NAV pays the employee directly)',
  'Inntektsmelding påkrevd': 'Income report required',
  'Klarte ikke å avslå søknaden.': 'Could not reject the request.',
  'Klarte ikke å filtrere fravær.': 'Could not filter absences.',
  'Klarte ikke å godkjenne fraværet.': 'Could not approve the absence.',
  'Klarte ikke å hente feriesaldo.': 'Could not load holiday balances.',
  'Klarte ikke å kansellere fraværet.': 'Could not cancel the absence.',
  'Klarte ikke å lagre feriekvoten.': 'Could not save the holiday allowance.',
  'Klarte ikke å lagre fraværsregistreringen.': 'Could not save the absence record.',
  'Klarte ikke å laste ferie og fravær.': 'Could not load holiday and absence data.',
  'Klarte ikke å laste ned PDF-filen.': 'Could not download the PDF file.',
  'Klarte ikke å laste ned XML-filen.': 'Could not download the XML file.',
  'Klarte ikke å oppdatere oppfølgingskalenderen.':
    'Could not update the follow-up calendar.',
  'Klarte ikke å oppdatere status.': 'Could not update status.',
  'Klarte ikke å opprette NAV-refusjonskravet.':
    'Could not create the NAV refund claim.',
  'Klarte ikke å opprette utkast til inntektsmelding.':
    'Could not create the income report draft.',
  'Klarte ikke å slette registreringen.': 'Could not delete the record.',
  'Skriv inn en begrunnelse for avslaget.': 'Enter a reason for the rejection.',
  'Velg ansatt og fyll ut fra- og til-dato.':
    'Select an employee and enter from and to dates.',
  'Velg ansatt og oppgi første fraværsdag eller knytt til et fravær.':
    'Select an employee and enter the first day of absence or link an absence.',
  'Vil du kansellere dette godkjente fraværet?':
    'Do you want to cancel this approved absence?',
  'Vil du slette denne fraværsregistreringen?':
    'Do you want to delete this absence record?',

  // =========================================================================
  // /hr/: HR & personnel
  // =========================================================================
  'Min lønn': 'My pay',
  'Samle personalmapper, lag norske arbeidsavtaler etter arbeidsmiljøloven § 14-6 som PDF, følg opp onboarding og offboarding, hold oversikt over sertifikater som utløper og registrer utlevert utstyr.':
    'Manage personnel files, generate Norwegian employment contracts compliant with the Working Environment Act (aml.) § 14-6 as PDF, track onboarding and offboarding, monitor expiring certificates, and log issued equipment.',
  'Henter HR- og personalopplysninger …': 'Loading HR and personnel data …',
  'HR-nøkkeltall': 'HR key figures',
  'Aktive ansatte': 'Active employees',
  'Usignerte avtaler': 'Unsigned contracts',
  'Åpne onboarding-oppgaver': 'Open onboarding tasks',
  'Utløpende sertifikater (60 d)': 'Expiring certificates (60 d)',
  'Ikke-innlevert utstyr': 'Unreturned equipment',
  Personalmapper: 'Personnel files',
  'Stillingstittel, avdeling, nærmeste leder, pårørende, prøvetid og oppsigelsestid per ansatt. Ansatte opprettes under':
    'Job title, department, line manager, next of kin, probation period, and notice period per employee. Employees are created under',
  'Stilling og avdeling': 'Title & department',
  'Nærmeste leder': 'Line manager',
  Pårørende: 'Next of kin',
  'Oppsigelsestid og prøvetid': 'Notice & probation period',
  'Ingen ansatte registrert ennå. Opprett ansatte under':
    'No employees registered yet. Create employees under',
  'Endre personalmappe': 'Edit personnel file',
  Stillingstittel: 'Job title',
  'F.eks. Systemutvikler': 'E.g. Software Engineer',
  'F.eks. Teknologi': 'E.g. Technology',
  'Pårørende (navn)': 'Next of kin (name)',
  'Pårørende (telefon)': 'Next of kin (phone)',
  Relasjon: 'Relationship',
  'F.eks. Ektefelle': 'E.g. Spouse',
  'Prøvetid utløper (valgfritt)': 'Probation ends (optional)',
  'Oppsigelsestid (måneder)': 'Notice period (months)',
  'Lagre personalmappe': 'Save personnel file',
  'Arbeidsavtaler (arbeidsmiljøloven § 14-6)':
    'Employment contracts (Working Environment Act § 14-6)',
  'Inneholder lovpålagte punkter etter arbeidsmiljøloven § 14-6 (oppdatert juli 2024): parter, arbeidssted, stilling, prøvetid, oppsigelsesfrister, lønn, arbeidstid, ferie, OTP og tariffavtale. Fødselsnummer trykkes aldri på PDF-avtalen.':
    'Includes statutory clauses under the Working Environment Act (aml.) § 14-6 (updated July 2024): parties, workplace, role, probation, notice periods, salary, working hours, holiday, OTP occupational pension, and collective agreement. National ID numbers are never printed on the PDF contract.',
  'Ny arbeidsavtale': 'New employment contract',
  'F.eks. Rådgiver': 'E.g. Advisor',
  Tiltredelsesdato: 'Start date',
  'Sluttdato (påkrevd ved midlertidig)': 'End date (required for temporary)',
  Arbeidssted: 'Workplace',
  'F.eks. Oslo / hybrid': 'E.g. Oslo / hybrid',
  'Ukentlig arbeidstid (timer)': 'Weekly working hours',
  'Månedslønn (kr, valgfritt)': 'Monthly salary (NOK, optional)',
  'Timelønn (kr, valgfritt)': 'Hourly rate (NOK, optional)',
  'Prøvetid (måneder, maks 6)': 'Probation period (months, max 6)',
  'Ved midlertidig ansettelse kan prøvetiden ikke overstige halvparten av avtalens lengde.':
    'For temporary employment, probation may not exceed half the duration of the contract.',
  'Tariffavtale (valgfritt)': 'Collective agreement (optional)',
  'F.eks. Virke / ingen tariffavtale': 'E.g. Virke / no collective agreement',
  'Opprett arbeidsavtale': 'Create employment contract',
  'Stilling og avtaletype': 'Role & contract type',
  'Periode og arbeidssted': 'Period & workplace',
  'Ingen arbeidsavtaler opprettet ennå.': 'No employment contracts created yet.',
  'Onboarding og offboarding': 'Onboarding & offboarding',
  'Opprett norsk standardmal for nyansatte eller avslutning av arbeidsforhold, eller legg til egne punkter.':
    'Apply the Norwegian standard template for new hires or departing employees, or add custom checklist items.',
  'Onboarding (nyansatt)': 'Onboarding (new hire)',
  'Offboarding (avslutning)': 'Offboarding (departure)',
  'Referansedato (tiltredelse / siste dag)': 'Reference date (start / last day)',
  'Bruk norsk standardmal': 'Apply Norwegian standard template',
  'Legg til sjekklistepunkt': 'Add checklist item',
  'F.eks. Gjennomgå HMS-rutiner og branninstruks':
    'E.g. Review HSE procedures and fire safety instructions',
  'Legg til oppgave': 'Add task',
  'Ingen sjekklistepunkter for dette valget ennå. Velg ansatt og klikk «Bruk norsk standardmal» for å komme raskt i gang.':
    'No checklist items for this selection yet. Select an employee and click "Apply Norwegian standard template" to get started quickly.',
  'Kurs og sertifikater': 'Courses & certificates',
  'Hold oversikt over HMS-kurs, førerkort, truckførerbevis, autorisasjoner og utløpsdatoer.':
    "Keep track of HSE courses, driver's licences, forklift certificates, authorisations, and expiry dates.",
  'Vis kun utløpte og utløpende innen 60 dager':
    'Show only expired and expiring within 60 days',
  'Registrer sertifikat': 'Register certificate',
  'Registrer kurs eller sertifikat': 'Register course or certificate',
  'Kurs / sertifikat': 'Course / certificate',
  'F.eks. HMS-kurs for ledere': 'E.g. HSE course for managers',
  'Utsteder (valgfritt)': 'Issuer (optional)',
  'F.eks. Arbeidstilsynet': 'E.g. Norwegian Labour Inspection Authority',
  'Utstedt dato (valgfritt)': 'Issue date (optional)',
  'Utløpsdato (valgfritt)': 'Expiry date (optional)',
  'Sertifikatnummer (valgfritt)': 'Certificate number (optional)',
  'Lagre sertifikat': 'Save certificate',
  'Utsteder og nummer': 'Issuer & number',
  Utløpsdato: 'Expiry date',
  'Ingen sertifikater registrert for dette filteret.':
    'No certificates registered for this filter.',
  Utstyrsregister: 'Equipment register',
  'Oversikt over PC, mobiltelefon, nøkler, adgangskort og annet utstyr utlevert til ansatte.':
    'Overview of laptops, mobile phones, keys, access cards, and other equipment issued to employees.',
  'Vis kun ikke-innlevert utstyr': 'Show only unreturned equipment',
  'Registrer utstyr': 'Register equipment',
  'Registrer utlevert utstyr': 'Register issued equipment',
  Utstyr: 'Equipment',
  'F.eks. MacBook Pro 14': 'E.g. MacBook Pro 14',
  'Serienummer (valgfritt)': 'Serial number (optional)',
  'Utlevert dato': 'Issued date',
  'Verdi (kr, valgfritt)': 'Value (NOK, optional)',
  'Lagre utstyr': 'Save equipment',
  'Utstyr og serienummer': 'Equipment & serial number',
  Utlevert: 'Issued',
  Innlevert: 'Returned',
  'Ingen utstyr registrert for dette filteret.':
    'No equipment registered for this filter.',

  // Dynamic strings for /hr/ & lib/hr.ts
  'Fast ansettelse': 'Permanent employment',
  'Midlertidig ansettelse': 'Temporary employment',
  'Ekstrahjelp / deltid': 'Part-time / casual',
  Tilkallingsvikar: 'On-call substitute',
  Styreverv: 'Board appointment',
  'Sendt til signering': 'Sent for signature',
  Signert: 'Signed',
  'Marker signert': 'Mark signed',
  'Send til signering': 'Send for signature',
  Avslutt: 'Terminate',
  'Etter avtale': 'By agreement',
  'Ikke utfylt': 'Not filled in',
  'Ikke registrert': 'Not registered',
  'Standard 3 mnd': 'Default 3 months',
  'Ingen utløpsdato': 'No expiry date',
  'Utløper i dag': 'Expires today',
  'Registrer innlevert': 'Mark returned',
  '(løpende)': '(permanent)',
  'Ingen punkter': 'No items',
  'Innleveringsdato (ÅÅÅÅ-MM-DD):': 'Return date (YYYY-MM-DD):',
  'Arbeidsavtalen er markert som signert.':
    'The employment contract has been marked as signed.',
  'Arbeidsavtalen er opprettet og klar for PDF-nedlasting.':
    'The employment contract has been created and is ready for PDF download.',
  'Sertifikatet er registrert.': 'The certificate has been registered.',
  'Utstyret er registrert som utlevert.':
    'The equipment has been registered as issued.',
  'Utstyret er registrert som innlevert.':
    'The equipment has been registered as returned.',
  'Klarte ikke å avslutte avtalen.': 'Could not terminate the contract.',
  'Klarte ikke å lagre personalmappen.': 'Could not save the personnel file.',
  'Klarte ikke å laste HR-opplysninger.': 'Could not load HR information.',
  'Klarte ikke å laste ned arbeidsavtale.':
    'Could not download the employment contract.',
  'Klarte ikke å legge til oppgaven.': 'Could not add the task.',
  'Klarte ikke å markere som signert.': 'Could not mark as signed.',
  'Klarte ikke å oppdatere avtalestatus.': 'Could not update contract status.',
  'Klarte ikke å oppdatere oppgaven.': 'Could not update the task.',
  'Klarte ikke å opprette arbeidsavtalen.':
    'Could not create the employment contract.',
  'Klarte ikke å opprette standardmal.': 'Could not apply the standard template.',
  'Klarte ikke å registrere innlevering.': 'Could not record equipment return.',
  'Klarte ikke å registrere sertifikatet.': 'Could not register the certificate.',
  'Klarte ikke å registrere utstyret.': 'Could not register the equipment.',
  'Klarte ikke å slette oppgaven.': 'Could not delete the task.',
  'Klarte ikke å slette sertifikatet.': 'Could not delete the certificate.',
  'Klarte ikke å slette utkastet.': 'Could not delete the draft.',
  'Klarte ikke å slette utstyrsposten.': 'Could not delete the equipment entry.',
  'Velg en bestemt ansatt før du bruker norsk standardmal.':
    'Select a specific employee before applying the Norwegian standard template.',
  'Velg en bestemt ansatt og skriv inn oppgaven.':
    'Select a specific employee and enter the task.',

  // =========================================================================
  // /lonn/: Payroll
  // =========================================================================
  Reiseregninger: 'Travel claims',
  'Gå til a-melding →': 'Go to A-melding →',
  'Før lønnsutbetaling': 'Record salary payout',
  'Før forskuddstrekk': 'Record withholding tax',
  'Før arbeidsgiveravgift': "Record employer's NIC (AGA)",
  'Før lønnsbetalinger': 'Record payroll payments',
  'Bokføring av lønnskjøringen rører ikke bankkontoen. Her godkjenner og fører du bankutbetalingene en etter en når pengene har gått ut av konto. Har du allerede importert betalingene fra Excel eller bank, hopper du over det som allerede står som betalt.':
    'Posting payroll does not deduct from your bank account. Approve and record each bank payment below once the money has left your account. If you already imported them from Excel or your bank, skip any already marked as paid.',
  'Åpne fullt betalingsskjema →': 'Open full payment form →',
  'Kjør fastlønn, timelønn, overtid, reiseregninger og NAV-refusjoner med 2026-satser, bokført i':
    'Run fixed salary, hourly wages, overtime, travel claims, and NAV refunds with 2026 rates, posted to',
  'med lønnsslipper.': 'with payslips.',
  'Forskuddstrekk fra 2026 og betaling til Skatteetaten (7694 05 24802)':
    'Withholding tax from 2026 and payment to Skatteetaten (7694 05 24802)',
  'Henter lønnsopplysninger …': 'Loading payroll information …',
  'Seksjoner for lønn': 'Payroll sections',
  Lønnskjøring: 'Payroll run',
  'Ansatte og skattekort': 'Employees & tax cards',
  'Naturalytelser og NAV': 'Benefits in kind & NAV',
  Lønnsinnstillinger: 'Payroll settings',
  'Virksomhetsnummer (underenhet) mangler.': 'Business sub-unit number is missing.',
  'Skatteetaten krever 9-sifret virksomhetsnummer før a-melding kan sendes.':
    'Skatteetaten requires a 9-digit sub-unit organisation number before A-melding can be submitted.',
  'Åpne lønnsinnstillinger →': 'Open payroll settings →',
  Lønnskjøringer: 'Payroll runs',
  'Forhåndsvis beregning og bilag før du oppretter utkast og bokfører. Bokførte lønnskjøringer kan ikke slettes eller endres, men kan reverseres med skriftlig begrunnelse.':
    'Preview calculations and journal entries before creating a draft and posting. Posted payroll runs cannot be deleted or edited, but can be reversed with a written reason.',
  'Ny lønnskjøring': 'New payroll run',
  'Velg år og måned, også for tidligere måneder i år. Du kan justere beløpene per ansatt under eller redigere utkastet direkte før du bokfører.':
    'Select year and month, including previous months this year. You can adjust amounts per employee below or edit the draft directly before posting.',
  'Utbetalingsdato (bilagsdato)': 'Payday (voucher date)',
  'Feriepengeoppgjør (juni: utbetaler opptjente feriepenger fra i fjor)':
    'June holiday pay settlement (pays out accrued holiday pay from last year)',
  'Halvt skattetrekk (november eller desember, gjelder ikke kildeskatt)':
    'Half-tax withholding (November or December, excludes PAYE/kildeskatt)',
  'Lønn per ansatt denne måneden': 'Salary per employee this month',
  'Juster grunnlønn eller legg til bonus bare for denne kjøringen. Ansattens faste arbeidsforhold endres ikke.':
    "Adjust base salary or add a bonus for this run only. The employee's fixed employment contract is not changed.",
  'Endre arbeidsforhold →': 'Edit employment →',
  'Grunnlønn denne måneden (kr)': 'Base salary this month (NOK)',
  'Skattetrekk denne måneden (kr)': 'Tax withheld this month (NOK)',
  'Grunnlønn (kr)': 'Base salary (NOK)',
  'Skattetrekk (kr)': 'Tax withheld (NOK)',
  'Auto (skattekort)': 'Auto (tax card)',
  'La «Skattetrekk denne måneden» stå tomt for å bruke skattekortet automatisk. Beløp kan ikke være lavere enn skattekortet.':
    'Leave "Tax withheld this month" blank to use the tax card automatically. Amounts cannot be lower than the tax card.',
  'Bonus (kr)': 'Bonus (NOK)',
  'Feriepenger utb. (kr)': 'Holiday pay paid (NOK)',
  'Avansert: ekstra skattetrekk': 'Advanced: extra tax withholding',
  'Overstyrer ansattens faste ekstra skattetrekk bare for denne kjøringen. La stå tomt for å bruke fast innstilling, eller skriv 0 for å trekke kun etter skattekortet. Ved halvt skattetrekk hoppes fast ekstra trekk over automatisk hvis du ikke fyller inn overstyring her.':
    "Overrides the employee's standing extra tax withholding for this run only. Leave blank to use the standing setting, or enter 0 to withhold strictly per the tax card. During half-tax runs, standing extra tax is skipped automatically unless you enter an override here.",
  'Ekstra trekk (kr)': 'Extra tax (NOK)',
  'Min. skatt (%)': 'Min. tax (%)',
  'Frivillig ekstra skattetrekk': 'Voluntary extra tax withholding',
  'Trekker mer skatt enn skattekortet, aldri mindre. For å trekke mindre skatt må skattekortet endres hos Skatteetaten.':
    'Withholds more tax than the tax card, never less. To withhold less tax, the tax card must be changed with Skatteetaten.',
  'Ekstra beløp per måned (kr)': 'Extra amount per month (NOK)',
  'Minimum skatteprosent (%)': 'Minimum tax rate (%)',
  'F.eks. 40': 'E.g. 40',
  'Ekstra skattetrekk i kroner må være 0 eller høyere.':
    'Extra tax withholding in NOK must be 0 or higher.',
  'Minimum skatteprosent må være større enn 0 og høyst 100 %.':
    'Minimum tax rate must be greater than 0 and at most 100%.',
  'Variable lønnslinjer (timelønn, overtid, bonus, provisjon, tillegg, trekk)':
    'Variable payroll lines (hourly wages, overtime, bonus, commission, allowances, deductions)',
  'Legg til variabel linje': 'Add variable line',
  'Godkjente reiseregninger klare for lønn':
    'Approved travel claims ready for payroll',
  'Kryss av for godkjente eller bokførte reiseregninger som skal utbetales sammen med denne lønnskjøringen. Trekkpliktig overskudd inngår automatisk i forskuddstrekk, AGA og a-melding.':
    "Tick approved or posted travel claims to pay out with this payroll run. Taxable excess is automatically included in withholding tax, employer's NIC (AGA), and A-melding.",
  'Forhåndsvis lønnskjøring': 'Preview payroll run',
  'Opprett utkast': 'Create draft',
  'Reise / utlegg': 'Travel / expenses',
  'Feriepenger utb.': 'Holiday pay paid',
  'Planlagt lønnsbilag (journal LONN)': 'Planned payroll voucher (journal LONN)',
  'Ingen lønnskjøringer registrert ennå. Velg periode over for å forhåndsvise og opprette et utkast.':
    'No payroll runs recorded yet. Select a period above to preview and create a draft.',
  'Reverser lønnskjøring': 'Reverse payroll run',
  'Skriftlig begrunnelse (lagres på motbilaget, minst 5 tegn)':
    'Written reason (saved on the reversal voucher, at least 5 characters)',
  'For eksempel: Feil månedslønn for en ansatt, erstattes av ny kjøring':
    'For example: Incorrect monthly salary for an employee, replaced by new run',
  'Bekreft reversering': 'Confirm reversal',
  'Fødselsnummer krypteres i databasen, vises alltid maskert og trykkes aldri på lønnsslipper.':
    'National ID numbers are encrypted in the database, always displayed masked, and never printed on payslips.',
  'Hent skattekort fra Skatteetaten': 'Fetch tax cards from Skatteetaten',
  'Krypteringsnøkkel for fødselsnummer (':
    'Encryption key for national ID numbers (',
  ') er ikke satt opp i denne installasjonen. Ansatte kan ikke opprettes før nøkkelen er konfigurert.':
    ') is not configured in this installation. Employees cannot be created until the key is set.',
  Fødselsnummer: 'National ID',
  'Arbeidsforhold og fastlønn': 'Employment & fixed salary',
  Ansattportal: 'Employee portal',
  'Ingen ansatte registrert ennå. Klikk «Legg til ansatt» for å registrere den første ansatte og et arbeidsforhold.':
    'No employees registered yet. Click "Add employee" to register your first employee and employment.',
  'Ny ansatt': 'New employee',
  'Ansattnummer (valgfritt)': 'Employee number (optional)',
  'Kontonummer for lønn (11 siffer, valgfritt)':
    'Salary bank account (11 digits, optional)',
  'Feriepengesats (valgfritt overstyringsvalg)':
    'Holiday pay rate (optional override)',
  'Lagre ansatt': 'Save employee',
  'Registrer skattekort manuelt': 'Enter tax card manually',
  Skattekorttype: 'Tax card type',
  'Tabellkort (8000/9000-serien)': 'Table card (8000/9000 series)',
  Prosentkort: 'Percentage card',
  Frikort: 'Tax-free card (frikort)',
  'Kildeskatt (flat sats, ingen halv skatt)':
    'PAYE withholding tax (flat rate, no half-tax)',
  'Mangler skattekort (50 % trekk)': 'Missing tax card (50% withholding)',
  'Tabellnummer (f.eks. 8000, 8010, 9010, 6300)':
    'Table number (e.g. 8000, 8010, 9010, 6300)',
  'Prosentsats (biinntekt / prosentkort / kildeskatt)':
    'Percentage rate (secondary income / percentage card / PAYE)',
  'Frikortbeløp (kr)': 'Tax-free card limit (NOK)',
  'Allerede brukt frikort hos annen arbeidsgiver (kr)':
    'Tax-free card already used with another employer (NOK)',
  'Nytt arbeidsforhold': 'New employment',
  'Sett datoen arbeidsforholdet startet, for eksempel 1. januar hvis du skal registrere tidligere måneder i år.':
    'Set the date the employment started, for example 1 January if you need to register previous months this year.',
  'Fast månedslønn (kr)': 'Fixed monthly salary (NOK)',
  'Skriv 0 hvis du endrer beløpet fra måned til måned eller bruker timelønn. Beløpet kan alltid justeres i lønnskjøringen.':
    'Enter 0 if you vary the amount from month to month or use hourly wages. You can always adjust the amount in each payroll run.',
  'Stillingsprosent (%)': 'FTE percentage (%)',
  'Timer per uke (100 % stilling)': 'Hours per week (100% FTE)',
  'Yrkeskode (STYRK-98, Yrkeskatalogen)': 'Occupation code (STYRK-98, Yrkeskatalogen)',
  'Søk på yrke eller 7-sifret kode, f.eks. daglig leder':
    'Search by occupation or 7-digit code, e.g. daglig leder',
  'Kode 1120105 er «Fylkesmann/statsforvalter» i Yrkeskatalogen (tidligere standardverdi). Kontroller at yrkeskoden stemmer, eller søk etter riktig stilling (for eksempel 1310101 for daglig leder med færre enn 10 ansatte, eller 1210203 med 10 eller flere).':
    'Code 1120105 is "County Governor (Fylkesmann/statsforvalter)" in Yrkeskatalogen (a previous default). Verify that this code is correct, or search for the right occupation (for example 1310101 for managing director with fewer than 10 employees, or 1210203 with 10 or more).',
  'Søk etter stilling i SSBs Yrkeskatalogen (STYRK-98) og velg fra listen. Kreves for ordinære arbeidsforhold før a-melding kan sendes.':
    'Search for a job title in Statistics Norway’s Yrkeskatalogen (STYRK-98) and select from the list. Required for ordinary employments before submitting A-melding.',
  'Yrkeskode (STYRK-98) må være 7 siffer. Søk etter stillingstittel og velg fra listen, eller la feltet stå tomt til senere.':
    'Occupation code (STYRK-98) must be 7 digits. Search by job title and select from the list, or leave blank for now.',
  'Nettolønn til utbetaling': 'Net pay to disburse',
  'Slett utkast til lønnskjøring': 'Delete payroll draft',
  'Arbeidsforhold-ID (valgfri, genereres automatisk)':
    'Employment ID (optional, generated automatically)',
  'Lagre arbeidsforhold': 'Save employment',
  'Legg til nytt arbeidsforhold': 'Add new employment',
  'Koble bruker til ansattportal': 'Link user to employee portal',
  'Når en ansatt er koblet til sin Myntos-brukerkonto, får vedkommende innsyn i egne lønnsslipper, skattekort og sammenstillingsoppgave under':
    'When an employee is linked to their Myntos user account, they gain access to their own payslips, tax card, and annual income statement under',
  'Ansattportal (ansatt.myntos.no) ↗': 'Employee portal (ansatt.myntos.no) ↗',
  'Myntos-bruker i selskapet': 'Myntos user in the company',
  'Lagre brukerkobling': 'Save user link',
  'Naturalytelser, utleggstrekk og lønnsarter':
    'Benefits in kind, fixed deductions & pay codes',
  'Naturalytelser (EKOM, firmabil, forsikring) øker skatte- og AGA-grunnlag og bokføres mot konto':
    "Benefits in kind (electronic communications, company car, insurance) increase the tax and employer's NIC (AGA) basis and are posted to account",
  '. Faste trekk (utleggstrekk, bidragstrekk, fagforening) trekkes fra nettolønn mot':
    '. Fixed deductions (wage garnishments, maintenance deductions, union dues) are deducted from net pay against',
  'Naturalytelser (EKOM, firmabil, forsikring)':
    'Benefits in kind (EKOM, company car, insurance)',
  'Legg til naturalytelse': 'Add benefit in kind',
  'Ny naturalytelse': 'New benefit in kind',
  'Type naturalytelse': 'Benefit type',
  'F.eks. Mobiltelefon og internett (EKOM)':
    'E.g. Mobile phone and internet (EKOM)',
  'Listepris som ny (kr)': 'List price as new (NOK)',
  'Førstegangsregistrert (år)': 'First registered (year)',
  'Drivlinje (fra 2027)': 'Drivetrain (from 2027)',
  'Velg drivlinje...': 'Select drivetrain...',
  'Elbil / hydrogen': 'Electric / hydrogen',
  'Ladbar hybrid (PHEV)': 'Plug-in hybrid (PHEV)',
  Diesel: 'Diesel',
  Bensin: 'Petrol',
  'Skattepliktig verdi per måned (kr)': 'Taxable value per month (NOK)',
  'EKOM: 366,00 kr/mnd (4 392 kr/år). Firmabil beregnes automatisk fra listepris og drivlinje (fra 2027).':
    'EKOM: NOK 366.00/month (NOK 4,392/year). Company car is calculated automatically from list price and drivetrain (from 2027).',
  'EKOM 2026: 366,00 kr/mnd (4 392 kr/år). Firmabil beregnes automatisk fra listepris.':
    'EKOM 2026: NOK 366.00/month (NOK 4,392/year). Company car is calculated automatically from list price.',
  'Sluttdato (valgfritt)': 'End date (optional)',
  'Lagre naturalytelse': 'Save benefit in kind',
  'Type og beskrivelse': 'Type & description',
  'Skattepliktig/mnd': 'Taxable/month',
  'Ingen naturalytelser registrert ennå.': 'No benefits in kind registered yet.',
  'Utleggstrekk, bidragstrekk og fagforening':
    'Garnishments, maintenance deductions & union dues',
  'Legg til fast trekk': 'Add fixed deduction',
  'Nytt fast trekk': 'New fixed deduction',
  Trekktype: 'Deduction type',
  'Kreditor / mottaker': 'Creditor / recipient',
  'F.eks. Namsfogden i Oslo': 'E.g. Enforcement Officer in Oslo',
  'Kontonummer kreditor (11 siffer, valgfritt)':
    'Creditor bank account (11 digits, optional)',
  'Fast beløp per måned (kr)': 'Fixed monthly amount (NOK)',
  'Eller prosent av bruttolønn (%)': 'Or percentage of gross salary (%)',
  'Total gjeld / maksbeløp (kr, valgfritt)':
    'Total debt / maximum amount (NOK, optional)',
  'Trekket stopper automatisk når gjelden er nedbetalt.':
    'The deduction stops automatically once the debt is paid off.',
  'Lagre fast trekk': 'Save fixed deduction',
  'Type og kreditor': 'Type & creditor',
  'Trekk/mnd': 'Deduction/month',
  'Trukket / restgjeld': 'Deducted / remaining debt',
  'Konto / KID': 'Account / KID',
  'Ingen faste trekk registrert ennå.': 'No fixed deductions registered yet.',
  'Egendefinerte lønnsarter (styrehonorar, frilanser, kår m.m.)':
    'Custom pay codes (board fees, freelancers, farm annuities, etc.)',
  'Ny lønnsart': 'New pay code',
  'Opprett egendefinert lønnsart': 'Create custom pay code',
  'F.eks. STYRE': 'E.g. BOARD',
  'F.eks. Styrehonorar': 'E.g. Board fee',
  'Regnskapskonto (NS 4102)': 'Ledger account (NS 4102)',
  'A-melding-beskrivelse': 'A-melding description',
  'AGA-pliktig (arbeidsgiveravgift)': "Subject to employer's NIC (AGA)",
  'Inngår i feriepengegrunnlag': 'Included in holiday pay basis',
  'Trekkpliktig (forskuddstrekk)': 'Subject to withholding tax',
  'Opprett lønnsart': 'Create pay code',
  'AGA / Feriepenger / Skatt': 'AGA / Holiday pay / Tax',
  'Ingen egendefinerte lønnsarter opprettet ennå. Du kan fortsatt velge Styrehonorar, Frilanser og Kår direkte under «Variable lønnslinjer».':
    'No custom pay codes created yet. You can still select Board fee, Freelancer, and Farm annuity directly under "Variable payroll lines".',
  'NAV-refusjon (sykepenger og foreldrepenger)':
    'NAV refund (sick pay & parental benefit)',
  'Bokfører krav mot NAV på konto': 'Posts claims against NAV to account',
  '(sykepenger) eller': '(sick pay) or',
  '(foreldre-/pleiepenger), samt redusert arbeidsgiveravgift på':
    "(parental/care allowance), plus reduced employer's NIC (AGA) on",
  'som automatisk trekkes fra i a-meldingen.':
    'which is automatically deducted in the A-melding.',
  'Utestående krav mot NAV (1579)': 'Outstanding NAV receivable (1579)',
  'Utbetalt fra NAV': 'Paid by NAV',
  'Redusert AGA (2770 / 5400)': 'Reduced AGA (2770 / 5400)',
  'Registrer og bokfør NAV-refusjonskrav': 'Record and post NAV refund claim',
  Ytelsestype: 'Benefit type',
  'Bokføringsdato (valgfritt, standard til-dato)':
    'Posting date (optional, defaults to end date)',
  'Refusjonsbeløp lønn (kr)': 'Salary refund amount (NOK)',
  'Refusjon feriepenger (kr, valgfritt)': 'Holiday pay refund (NOK, optional)',
  'Referanse (valgfritt)': 'Reference (optional)',
  'F.eks. IM-2026-01': 'E.g. IM-2026-01',
  'Bokfør NAV-refusjonskrav': 'Post NAV refund claim',
  'Ytelse og periode': 'Benefit & period',
  Refusjon: 'Refund',
  'Redusert AGA': 'Reduced AGA',
  'Ingen NAV-refusjonskrav registrert ennå.': 'No NAV refund claims recorded yet.',
  'Virksomhetsnummer (underenhet), AGA-sone, feriepengesats, OTP og standard utbetalingsdag.':
    'Sub-unit organisation number, AGA zone, holiday pay rate, OTP occupational pension, and default payday.',
  'Virksomhetsnummer (underenhet, 9 siffer)':
    'Business sub-unit number (9 digits)',
  'AGA-sone': 'AGA zone',
  'AGA beregningsregel': 'AGA calculation rule',
  'Generelle næringer': 'General industries',
  'Landbruk / primærnæring': 'Agriculture / primary industries',
  'Standard feriepengesats': 'Default holiday pay rate',
  'Selskapet er omfattet av OTP (obligatorisk tjenestepensjon)':
    'Company has mandatory occupational pension (OTP)',
  'Enperson-AS (eier som eneste ansatt) er normalt unntatt fra OTP-plikt. Fjern avkryssingen hvis selskapet ikke betaler tjenestepensjon.':
    'One-person limited companies (owner as sole employee) are normally exempt from OTP. Uncheck this if the company does not pay occupational pension.',
  'OTP-sats (%, f.eks. 2,0 for 2 %)': 'OTP pension rate (%, e.g. 2.0 for 2%)',
  'OTP-sats (desimaltall, f.eks. 0.0200 for 2 %)':
    'OTP pension rate (decimal, e.g. 0.0200 for 2%)',
  'Standard utbetalingsdag i måneden (1-31)':
    'Default payday of the month (1–31)',
  'OTP-leverandør (valgfritt)': 'OTP provider (optional)',
  'OTP-leverandør org.nr. (valgfritt)': 'OTP provider org. no. (optional)',
  'Vis eget felt for skattetrekk i lønnskjøringer':
    'Show tax withholding column in payroll runs',
  'Legger til kolonnen «Skattetrekk denne måneden (kr)» direkte i lønnstabellen slik at du kan oppgi ønsket totalt forskuddstrekk uten å regne ut ekstra beløp. Kan bare øke trekket over skattekortet, aldri trekke mindre (skattebetalingsloven § 5-5).':
    'Adds a "Tax withheld this month (NOK)" column directly to the payroll table so you can enter a target total withholding amount without calculating extra tax on top. Can only increase withholding above the tax card, never below it (Tax Payment Act § 5-5).',
  'Virksomhetsnummer (underenhet, 9 siffer) er påkrevd av Skatteetaten før a-melding kan sendes.':
    'A 9-digit sub-unit organisation number is required by Skatteetaten before submitting A-melding.',
  'Lagre lønnsinnstillinger': 'Save payroll settings',

  // Dynamic strings for /lonn/ & lib/lonn.ts & lib/hr.ts
  'Fra 1. januar 2026 er obligatorisk skattetrekkskonto (konto 1950) avviklet. Forskuddstrekk skal betales direkte til Skatteetaten (konto 7694 05 24802) senest første virkedag etter lønnsutbetalingen.':
    'From 1 January 2026, the mandatory tax withholding account (account 1950) has been abolished. Withholding tax must be paid directly to Skatteetaten (account 7694 05 24802) no later than the first business day after payday.',
  'Viktig ved betaling til Skatteetaten (7694 05 24802): Merk aldri bankoverføringen med «Lønn» eller «SALARY» i nettbanken, ellers kan banken fjerne KID-nummeret slik at betalingen ikke blir registrert riktig hos Skatteetaten.':
    'Important when paying Skatteetaten (7694 05 24802): Never mark the bank transfer with "Lønn" or "SALARY" in online banking, as the bank may strip the KID reference and prevent the payment from registering properly with Skatteetaten.',
  'Sone 1 (14,1 %)': 'Zone 1 (14.1%)',
  'Sone 1a (10,6 % inntil 850 000 kr fribeløp, deretter 14,1 %)':
    'Zone 1a (10.6% up to NOK 850,000 allowance, then 14.1%)',
  'Sone 2 (10,6 %)': 'Zone 2 (10.6%)',
  'Sone 3 (6,4 %)': 'Zone 3 (6.4%)',
  'Sone 4 (5,1 %)': 'Zone 4 (5.1%)',
  'Sone 4a (7,9 %, primærnæring 5,1 %)': 'Zone 4a (7.9%, primary industries 5.1%)',
  'Sone 5 (0,0 %, Nord-Troms og Finnmark)': 'Zone 5 (0.0%, Nord-Troms & Finnmark)',
  '10,2 % (4 uker + 1 dag)': '10.2% (4 weeks + 1 day)',
  '12,0 % (5 uker ferie)': '12.0% (5 weeks holiday)',
  '12,5 % (60+, 4 uker + 1 dag)': '12.5% (60+, 4 weeks + 1 day)',
  '14,3 % (60+, 5 uker ferie)': '14.3% (60+, 5 weeks holiday)',
  '0 % (ingen feriepenger)': '0% (no holiday pay)',
  '10,2 % (4 uker + 1 dag, lovens minimum)':
    '10.2% (4 weeks + 1 day, statutory minimum)',
  '12,0 % (5 uker ferie, standard i AS)':
    '12.0% (5 weeks holiday, standard in AS)',
  '12,5 % (over 60 år med 4 uker + 1 dag)':
    '12.5% (age 60+ with 4 weeks + 1 day)',
  '14,3 % (over 60 år med 5 uker ferie)': '14.3% (age 60+ with 5 weeks holiday)',
  '0 % (ingen feriepenger, utenfor ferieloven)':
    '0% (no holiday pay, outside the Holidays Act)',
  'Alle som ansettes senere, starter også på 0 %, og de har krav på minst 10,2 %. Gjelder det bare eieren, sett 0 % på eierens egen ansattprofil i stedet («Endre» under «Ansatte og skattekort»).':
    "Anyone hired later also starts on 0%, and they are entitled to at least 10.2%. If this is only about the owner, set 0% on the owner's own employee profile instead (Change, under Employees & tax cards).",
  'Velg 0 % bare når ferieloven ikke gjelder, for eksempel for en eier som er eneste ansatt og ikke arbeider underordnet noen (ferieloven § 2). Alle andre har krav på minst 10,2 %.':
    'Choose 0% only when the Holidays Act does not apply, for example for an owner who is the only employee and works under no one else (ferieloven § 2). Everyone else is entitled to at least 10.2%.',
  'Bruk selskapets standard': 'Use company default',
  'EKOM (telefon / bredbånd, 366 kr/mnd)':
    'EKOM (phone / broadband, NOK 366/month)',
  'Firmabil (standardregel)': 'Company car (standard rule)',
  'Firmabil (standardregel 30 % / 20 %)':
    'Company car (standard rule 30% / 20%)',
  'Skattepliktig forsikring': 'Taxable insurance',
  'Fri bolig / losji': 'Free housing / lodging',
  'Annen naturalytelse': 'Other benefit in kind',
  'Utleggstrekk (namsmann / skatt)': 'Wage garnishment (enforcement / tax)',
  'Bidragstrekk (NAV Innkreving)': 'Maintenance deduction (NAV Innkreving)',
  Fagforeningskontingent: 'Trade union dues',
  'Annet fast lønnstrekk': 'Other fixed salary deduction',
  'Tillegg / godtgjørelse': 'Allowance / supplement',
  'Styrehonorar (konto 5330, uten feriepenger)':
    'Board fee (account 5330, no holiday pay)',
  'Frilanser / oppdragstaker (konto 5300, uten feriepenger)':
    'Freelancer / contractor (account 5300, no holiday pay)',
  'Kår / føderåd (uten AGA og feriepenger)':
    'Farm annuity / kår (no AGA or holiday pay)',
  'Trekk i bruttolønn': 'Gross salary deduction',
  Overtid: 'Overtime',
  'Bonus / gratiale': 'Bonus / gratuity',
  'Tillegg (f.eks. ulempetillegg)': 'Allowance (e.g. inconvenience allowance)',
  'Trekk i lønn': 'Salary deduction',
  'Bokført krav (1579)': 'Posted receivable (1579)',
  'Ikke koblet': 'Not linked',
  'Koble bruker': 'Link user',
  'Registrer utbetalt': 'Mark paid',
  'Juster utkast': 'Adjust draft',
  'Lagre og beregn på nytt': 'Save and recalculate',
  'Slett utkast': 'Delete draft',
  'Forskuddstrekk, nettolønn, feriepenger, AGA og OTP beregnes på nytt automatisk når du lagrer.':
    "Withholding tax, net pay, holiday pay, employer's NIC (AGA), and OTP are recalculated automatically when you save.",
  'Ingen ansatte har registrert arbeidsforhold ennå. Legg til et arbeidsforhold under Ansatte og skattekort før du kjører lønn.':
    'No employees have a registered employment yet. Add an employment under Employees & tax cards before running payroll.',
  'Inkluderer 1 variabel linje (beholdes)': 'Includes 1 variable line (kept)',
  'Oppgi en gyldig utbetalingsdato.': 'Enter a valid payday.',
  'Oppgi en gyldig OTP-sats i prosent mellom 0 og 25.':
    'Enter a valid OTP rate in percent between 0 and 25.',
  'OTP-sats må være mellom 0 % og 25 %.': 'OTP rate must be between 0% and 25%.',
  'Klarte ikke å oppdatere utkastet.': 'Could not update the draft.',
  'Valgfri tekst': 'Optional text',
  'Timesats (kr)': 'Hourly rate (NOK)',
  'Oppgi listepris som ny for automatisk 2026 firmabilberegning.':
    'Enter list price as new for automatic 2026 company car calculation.',
  'Oppgi listepris som ny for automatisk firmabilberegning.':
    'Enter list price as new for automatic company car calculation.',
  'Oppgi listepris som ny og velg drivlinje for automatisk firmabilberegning fra 2027.':
    'Enter list price as new and select drivetrain for automatic company car calculation from 2027.',
  'Velg drivlinje for automatisk 2027-beregning (20 % av listepris + fast kostnadstillegg), eller oppgi månedlig verdi manuelt.':
    'Select a drivetrain for automatic 2027 calculation (20% of list price + fixed cost surcharge), or enter a monthly value manually.',
  'Velg en gyldig drivlinje for firmabil.':
    'Select a valid drivetrain for the company car.',
  'Velg drivlinje for firmabil fra 2027, eller oppgi skattepliktig verdi per måned manuelt.':
    'Select a drivetrain for a company car from 2027, or enter the taxable value per month manually.',
  'Naturalytelsen er registrert.': 'Benefit in kind has been registered.',
  'Det faste trekket er registrert.': 'Fixed deduction has been registered.',
  'NAV-refusjonskravet er reversert.': 'The NAV refund claim has been reversed.',
  'Oppgi skriftlig begrunnelse for reversering av NAV-refusjonen (minst 5 tegn):':
    'Enter a written reason for reversing the NAV refund (at least 5 characters):',
  'Begrunnelsen må være minst 5 tegn.':
    'The reason must be at least 5 characters.',
  'Beløp (kr)': 'Amount (NOK)',
  'Bokfør lønnskjøring': 'Post payroll run',
  'EKOM: maks 4 392 kr/år (366,00 kr/mnd). La feltet stå tomt for standardsats.':
    'EKOM: max NOK 4,392/year (NOK 366.00/month). Leave blank for the standard rate.',
  'EKOM 2026: maks 4 392 kr/år (366,00 kr/mnd). La feltet stå tomt for standardsats.':
    'EKOM 2026: max NOK 4,392/year (NOK 366.00/month). Leave blank for the standard rate.',
  Feriepengeoppgjør: 'Holiday pay settlement',
  'Genereres ved bokføring': 'Generated on posting',
  'Ingen brukerkobling': 'No user linked',
  'Klarte ikke å bokføre NAV-refusjonskravet.':
    'Could not post the NAV refund claim.',
  'Klarte ikke å bokføre NAV-utbetaling.': 'Could not post the NAV payout.',
  'Klarte ikke å bokføre lønnskjøringen.': 'Could not post the payroll run.',
  'Klarte ikke å forhåndsvise lønnskjøringen.':
    'Could not preview the payroll run.',
  'Klarte ikke å hente ansattlisten.': 'Could not load the employee list.',
  'Klarte ikke å hente skattekort fra Skatteetaten.':
    'Could not fetch tax cards from Skatteetaten.',
  'Klarte ikke å lagre arbeidsforholdet.': 'Could not save the employment.',
  'Klarte ikke å lagre den ansatte.': 'Could not save the employee.',
  'Klarte ikke å lagre det faste trekket.': 'Could not save the fixed deduction.',
  'Klarte ikke å lagre lønnsinnstillingene.':
    'Could not save the payroll settings.',
  'Klarte ikke å lagre naturalytelsen.': 'Could not save the benefit in kind.',
  'Klarte ikke å lagre skattekortet.': 'Could not save the tax card.',
  'Klarte ikke å laste lønnsopplysninger.': 'Could not load payroll data.',
  'Klarte ikke å oppdatere brukerkoblingen.': 'Could not update the user link.',
  'Klarte ikke å oppdatere naturalytelsen.':
    'Could not update the benefit in kind.',
  'Klarte ikke å oppdatere trekket.': 'Could not update the deduction.',
  'Klarte ikke å opprette lønnsarten.': 'Could not create the pay code.',
  'Klarte ikke å opprette utkast til lønnskjøring.':
    'Could not create the draft payroll run.',
  'Klarte ikke å reversere NAV-refusjonen.': 'Could not reverse the NAV refund.',
  'Klarte ikke å reversere lønnskjøringen.':
    'Could not reverse the payroll run.',
  'Klarte ikke å slette lønnsarten.': 'Could not delete the pay code.',
  'Klarte ikke å slette naturalytelsen.':
    'Could not delete the benefit in kind.',
  'Klarte ikke å slette trekket.': 'Could not delete the deduction.',
  'Lønnsart (valgfritt)': 'Pay code (optional)',
  'Lønnsarten er opprettet.': 'The pay code has been created.',
  'Lønnsinnstillingene er lagret.': 'Payroll settings have been saved.',
  'Lønnskjøringen er reversert med motbilag i journal LONN.':
    'The payroll run has been reversed with a counter-voucher in journal LONN.',
  'Lønnsslipp PDF': 'Payslip PDF',
  'Mangler ansattkobling (koble til ansatt på /reise/ først)':
    'Missing employee link (link to an employee on /reise/ first)',
  'Mangler arbeidsforhold': 'No employment record',
  'Mottatt utbetaling fra NAV er bokført (1920 / 1579).':
    'Received payment from NAV has been posted (1920 / 1579).',
  'Oppgi antall timer per uke for 100 % stilling.':
    'Enter weekly hours for a 100% position.',
  'Oppgi en gyldig fast månedslønn i kroner, for eksempel 55 000 eller 55000,00.':
    'Enter a valid fixed monthly salary in NOK, for example 55 000 or 55000.00.',
  'Oppgi en gyldig startdato.': 'Enter a valid start date.',
  'Oppgi en gyldig sluttdato.': 'Enter a valid end date.',
  'Sluttdato kan ikke være før startdato.': 'End date cannot be earlier than start date.',
  'Velg ansatt.': 'Select an employee.',
  'Oppgi en beskrivelse for naturalytelsen.':
    'Enter a description for the benefit in kind.',
  'Oppgi en gyldig skattepliktig verdi per måned (kr).':
    'Enter a valid taxable value per month (NOK).',
  'Oppgi en gyldig listepris som ny (større enn 0 kr).':
    'Enter a valid list price as new (greater than 0 NOK).',
  'Førstegangsregistrert (år) må være et årstall mellom 1950 og 2100.':
    'First registration year must be a year between 1950 and 2100.',
  'Oppgi enten listepris som ny eller skattepliktig verdi per måned for firmabil.':
    'Enter either list price as new or taxable value per month for a company car.',
  'Oppgi kreditor eller mottaker for det faste trekket.':
    'Enter the creditor or recipient for the fixed deduction.',
  'Oppgi et gyldig fast månedsbeløp større enn 0 kr.':
    'Enter a valid fixed monthly amount greater than 0 NOK.',
  'Trekkprosent må være et tall mellom 0 og 100.':
    'Deduction percentage must be a number between 0 and 100.',
  'Oppgi enten fast månedsbeløp eller prosentsats av bruttolønn, ikke begge.':
    'Enter either a fixed monthly amount or a percentage of gross pay, not both.',
  'Oppgi enten fast månedsbeløp eller prosentsats av bruttolønn.':
    'Enter either a fixed monthly amount or a percentage of gross pay.',
  'Samlet gjeldsbeløp må være større enn 0 kr.':
    'Total debt amount must be greater than 0 NOK.',
  'Oppgi en gyldig kode for lønnsarten (bokstaver, tall, bindestrek eller understrek).':
    'Enter a valid pay code (letters, digits, hyphen, or underscore).',
  'Oppgi et navn for lønnsarten.': 'Enter a name for the pay code.',
  'Regnskapskonto må være en 4-sifret NS 4102-konto (1000–8999).':
    'Ledger account must be a 4-digit NS 4102 account (1000–8999).',
  'Oppgi fast månedslønn i kroner (skriv 0 ved ren timelønn).':
    'Enter fixed monthly salary in NOK (enter 0 for hourly-only employees).',
  'Oppgi skattepliktig verdi per måned (kr).':
    'Enter taxable value per month (NOK).',
  'Oppgi stillingsprosent mellom 0 og 100.':
    'Enter an FTE percentage between 0 and 100.',
  'Oppgi utbetalingsdato fra NAV (ÅÅÅÅ-MM-DD):':
    'Enter payment date from NAV (YYYY-MM-DD):',
  'Registrer minst en ansatt før du legger til variable lønnslinjer.':
    'Register at least one employee before adding variable payroll lines.',
  'Stillingsprosent må være et tall mellom 0 og 100.':
    'FTE percentage must be a number between 0 and 100.',
  'Timer per uke for 100 % stilling må være større enn 0 og høyst 168.':
    'Weekly hours for a 100% position must be greater than 0 and at most 168.',
  'Trekk i nettolønn (etter skatt)': 'Net pay deduction (after tax)',
  'Velg ansatt og fyll ut periode og refusjonsbeløp.':
    'Select an employee and enter the period and refund amount.',
  'bokført på 2910': 'posted to 2910',
  'godkjent, bokføres i LONN': 'approved, will be posted in LONN',

  // =========================================================================
  // /min-lonn/: Employee portal redirect
  // =========================================================================
  'Ansattportalen har flyttet til ansatt.myntos.no | Myntos':
    'The Employee Portal has moved to ansatt.myntos.no | Myntos',
  'Myntos Ansattportal': 'Myntos Employee Portal',
  'Min lønn har flyttet til Ansattportalen':
    'My pay has moved to the Employee Portal',
  'Lønnsslipper, skattekort, sammenstillingsoppgave, vakter, ferie og utlegg er nå samlet på':
    'Payslips, tax cards, annual income statements, shifts, holiday, and expenses are now gathered at',
  ', helt adskilt fra selskapets regnskap.':
    ", completely separate from the company's accounts.",
  'Åpne ansatt.myntos.no →': 'Open ansatt.myntos.no →',

  // =========================================================================
  // /reise/: Travel, expenses & mileage log
  // =========================================================================
  'Reise, utlegg og kjørebok': 'Travel, expenses & mileage log',
  'Registrer reiseregninger, utlegg og ENK-kjørebok etter norske 2026-satser, med bokføring i':
    'Record travel claims, expenses, and sole proprietorship (ENK) mileage logs using 2026 Norwegian rates, posted to',
  'og dokumentasjons-PDF.': 'with PDF documentation.',
  'Henter reise og kjørebok …': 'Loading travel claims and mileage log …',
  'Velg visning': 'Select view',
  'Reiseregning og utlegg': 'Travel claims & expenses',
  'Kjørebok (ENK)': 'Mileage log (ENK)',
  '2026-satser og satskalkulator (trekkfri sats vs. Statens reiseregulativ)':
    '2026 rates & rate calculator (tax-free rate vs. Government Travel Allowance)',
  'Merk: Satsene for valgt år er foreløpige og bygger på siste bekreftede år (2026).':
    'Note: Rates for the selected year are provisional and based on the last confirmed year (2026).',
  'Prøv satskalkulator': 'Try rate calculator',
  Kilometer: 'Kilometres',
  'Passasjerer (+1,00 kr/km)': 'Passengers (+NOK 1.00/km)',
  Diettype: 'Per diem type',
  'Ingen diett': 'No per diem',
  'Dagsreise 6 til 12 timer': 'Day trip 6 to 12 hours',
  'Dagsreise over 12 timer': 'Day trip over 12 hours',
  'Overnatting på hotell (uten måltider)': 'Overnight at hotel (without meals)',
  'Hybel uten kokemulighet / pensjonat':
    'Lodging without cooking facilities / guesthouse',
  'Hybel med kokemulighet / privat': 'Lodging with cooking facilities / private',
  'Langtransport (døgn)': 'Long-haul transport (per 24 h)',
  'Døgn / dager': '24-hour periods / days',
  'Ulegitimert nattillegg (netter)':
    'Unsubstantiated overnight allowance (nights)',
  'Tilhenger / utstyr (+1,00 kr/km)': 'Trailer / equipment (+NOK 1.00/km)',
  'Skogs- / anleggsvei (+1,00 kr/km)':
    'Forest / construction road (+NOK 1.00/km)',
  'Frokost dekket (-20 %)': 'Breakfast covered (-20%)',
  'Lunsj dekket (-30 %)': 'Lunch covered (-30%)',
  'Middag dekket (-50 %)': 'Dinner covered (-50%)',
  Trekkfritt: 'Tax-free',
  'Trekkpliktig (AGA)': "Taxable (employer's NIC)",
  'Overskytende beløp over Skatteetatens trekkfrie sats er trekkpliktig og gir grunnlag for arbeidsgiveravgift (AGA) i a-meldingen.':
    "Any amount exceeding Skatteetaten's tax-free rate is taxable and forms part of the employer's NIC (AGA) basis in the A-melding.",
  'Lovfestede satser': 'Statutory rates',
  'Skatteetaten trekkfri': 'Skatteetaten tax-free',
  'Statens reiseregulativ': 'Government travel rates',
  'Trekkpliktig tillegg': 'Taxable excess',
  'Enkeltpersonforetak (ENK):': 'Sole proprietorship (ENK):',
  'Innehaver i ENK kan ikke kreve diett eller ulegitimert nattillegg etter fast sats (skatteloven § 6-1). Faktiske, dokumenterte utgifter til kost og hotell på yrkesreise føres som':
    'Sole proprietors cannot claim fixed-rate per diem or unsubstantiated overnight allowances (Tax Act § 6-1). Actual, documented meal and hotel expenses on business travel are recorded as',
  'utlegg med kvittering': 'receipt-backed expenses',
  'på konto': 'to account',
  '. Privat bil i næring føres i fanen':
    '. Private car used for business is recorded under the tab',
  'Kjørebok for privat bil i næring (kun ENK)':
    'Mileage log for private car in business (ENK only)',
  'Standardfradraget på': 'The standard deduction of',
  'ført på konto': 'posted to account',
  'gjelder kun enkeltpersonforetak (ENK) inntil 6 000 km per år. For aksjeselskap (AS) og andre arbeidsgivere føres bilgodtgjørelse som kjørelinje i en vanlig reiseregning på konto':
    'applies only to sole proprietorships (ENK) up to 6,000 km per year. For limited companies (AS) and other employers, mileage allowance is recorded as a driving line on a standard travel claim to account',
  'Kjørebokstatus (grense 6 000 km per bil)':
    'Mileage log status (6,000 km limit per vehicle)',
  'Grensen på': 'The limit of',
  'under 6 000 km per inntektsår': 'under 6,000 km per income year',
  'gjelder per bil. Kommer næringskjøringen opp i 6 000 km eller mer, regnes bilen som':
    'applies per vehicle. If business driving reaches 6,000 km or more, the vehicle is classified as a',
  yrkesbil: 'business vehicle',
  'og kan ikke lenger bruke kilometersatsen på 3,50 kr/km.':
    'and can no longer use the NOK 3.50/km mileage rate.',
  'Bokført i år': 'Posted this year',
  'I utkast / godkjent': 'In draft / approved',
  'Bokført fradrag (7080)': 'Posted deduction (7080)',
  'Reiseregninger og utlegg': 'Travel claims & expenses',
  Utbetalt: 'Paid out',
  '+ Ny reiseregning / utlegg': '+ New travel claim / expense',
  'Ingen registreringer funnet for valgt filter.':
    'No records found for the selected filter.',
  'Ny reiseregning eller utleggsrapport': 'New travel claim or expense report',
  'Du har lesetilgang til dette regnskapet. Medlemmer med skrivetilgang kan opprette, godkjenne og bokføre reiseregninger og utlegg.':
    'You have read-only access to these accounts. Members with write access can create, approve, and post travel claims and expenses.',
  'Type krav': 'Claim type',
  'Reiseregning (kjøring, diett, utlegg)':
    'Travel claim (mileage, per diem, expenses)',
  'Utleggsrapport (kvitteringsutlegg)': 'Expense report (receipt-backed outlays)',
  Satsordning: 'Rate scheme',
  'Trekkfrie satser (Skatteetaten)': 'Tax-free rates (Skatteetaten)',
  'Statens reiseregulativ (5,30 kr/km)': 'Government travel rates (NOK 5.30/km)',
  'Statens sats gir trekkpliktig overskudd som rapporteres i a-meldingen.':
    'The government rate produces a taxable excess that is reported in the A-melding.',
  'Navn på den som krever': 'Claimant name',
  'Koblet til ansatt i lønn (valgfritt)':
    'Linked to payroll employee (optional)',
  'Kobling til ansatt gjør at reiseregningen kan utbetales og rapporteres i a-meldingen via':
    'Linking an employee allows the travel claim to be paid out and reported in the A-melding via',
  'For eksempel Kundebesøk Bergen eller Kontorutlegg mars':
    'For example Client visit Bergen or Office expenses March',
  'Reisemål (valgfritt)': 'Destination (optional)',
  Bergen: 'e.g. Bergen',
  'Formål med reisen eller utlegget': 'Purpose of travel or expense',
  'Prosjektmøte med kunde og befaring på anlegg':
    'Project meeting with client and site inspection',
  'Avreise (valgfritt)': 'Departure (optional)',
  'Hjemkomst (valgfritt)': 'Return (optional)',
  '+ Legg til linje': '+ Add line',
  'Trekkpliktig (AGA-grunnlag)': "Taxable (employer's NIC basis)",
  'Ny kjørebokføring (ENK)': 'New mileage log entry (ENK)',
  'Du har lesetilgang til dette regnskapet. Medlemmer med skrivetilgang kan registrere og bokføre kjørebok.':
    'You have read-only access to these accounts. Members with write access can record and post mileage logs.',
  'Sjåfør / innehaver': 'Driver / proprietor',
  'For eksempel Kjørebok mars 2026': 'For example Mileage log March 2026',
  'Registreringsnummer (valgfritt)': 'Registration number (optional)',
  EK12345: 'e.g. EK12345',
  'Bruk samme reg.nr. per bil for riktig 6 000 km-kontroll.':
    'Use the same registration number per vehicle for accurate 6,000 km tracking.',
  'Overordnet formål (valgfri standardtekst for turene)':
    'Overall purpose (optional default text for trips)',
  'Kundebesøk og befaringer': 'Client visits and site inspections',
  Kjøreturer: 'Trips',
  '+ Legg til tur': '+ Add trip',
  'Sum kilometer': 'Total kilometres',
  'Beregnet fradrag (7080 / 2060)': 'Calculated deduction (7080 / 2060)',
  'Lagre kjørebok som utkast': 'Save mileage log as draft',

  // Dynamic strings for /reise/ & lib/reise.ts
  Reiseregning: 'Travel claim',
  Utleggsrapport: 'Expense report',
  'Skatteetatens trekkfrie sats': 'Skatteetaten tax-free rate',
  Kjøring: 'Mileage',
  Diett: 'Per diem',
  Nattillegg: 'Overnight allowance',
  Utlegg: 'Expense',
  Linjetype: 'Line type',
  'Oslo kontor': 'Oslo office',
  'Drammen kunde': 'Client site',
  Til: 'To',
  Passasjerer: 'Passengers',
  'Reg.nr (valgfritt)': 'Reg. no. (optional)',
  'Innland (Norge)': 'Domestic (Norway)',
  'Valgfri kommentar': 'Optional comment',
  'Overnatting privat eller uten kvittering':
    'Private overnight stay or without receipt',
  'Antall netter (452 kr/natt)': 'Number of nights (NOK 452/night)',
  'Flybillett, hotell, parkering eller servering':
    'Flight ticket, hotel, parking, or meals',
  'Beregnes automatisk': 'Calculated automatically',
  'Valgfri (henter Norges Bank)': 'Optional (fetches Norges Bank rate)',
  'Valutakurs (valgfri)': 'Exchange rate (optional)',
  'NOK (valgfri overstyring)': 'NOK (optional override)',
  'Oppdater utkast': 'Update draft',
  'Utkastet er oppdatert.': 'The draft has been updated.',
  'Privat bil (uten reg.nr.)': 'Private vehicle (no reg. no.)',
  'Fra-adresse': 'From address',
  'Til-adresse': 'To address',
  'Storgata 1, Oslo': 'e.g. Storgata 1, Oslo',
  'Industriveien 12, Lillestrøm': 'e.g. Industriveien 12, Lillestrøm',
  Kravstiller: 'Claimant',
  Utbetalingsbilag: 'Payout voucher',
  Reversering: 'Reversal',
  'Importer AutoPASS CSV': 'Import AutoPASS CSV',
  'Registrer utbetaling': 'Record payout',
  'Last opp kvittering': 'Upload receipt',
  Detaljer: 'Details',
  Trekkpliktig: 'Taxable',
  'Handlingen feilet.': 'The action failed.',
  '1920 Bankinnskudd': '1920 Bank account',
  '1900 Kontanter': '1900 Cash',
  Utbetalingsdato: 'Payout date',
  Betalingskonto: 'Payment account',
  'Tillegg: passasjer, tilhenger/utstyr, skogs-/anleggsvei':
    'Supplements: passenger, trailer/equipment, forest/construction road',
  'Ulegitimert nattillegg (innland)':
    'Unsubstantiated overnight allowance (domestic)',
  'Frokost -20 %, lunsj -30 %, middag -50 %':
    'Breakfast -20%, lunch -30%, dinner -50%',
  'Ikke tillatt for ENK': 'Not permitted for ENK',
  '0,00 kr/km': '0.00 NOK/km',
  '7140 Reisekostnad, ikke opplysningspliktig (billetter, hotell, bom)':
    '7140 Travel expense, non-reportable (tickets, hotel, tolls)',
  '7160 Diettkostnad, ikke opplysningspliktig (faktisk mat på reise)':
    '7160 Meal expense, non-reportable (actual meals on travel)',
  '7130 Reisekostnad, opplysningspliktig': '7130 Travel expense, reportable',
  '7100 Bilgodtgjørelse, opplysningspliktig':
    '7100 Mileage allowance, reportable',
  '0 - Ingen mva (mat/servering, bompenger, utland, ikke mva-reg.)':
    '0 - No VAT (meals, tolls, foreign, non-VAT registered)',
  '13 - Inngående mva 12 % (persontransport, hotell, kino)':
    '13 - Input VAT 12% (passenger transport, hotel, cinema)',
  '1 - Inngående mva 25 % (ordinære kjøp)':
    '1 - Input VAT 25% (standard purchases)',
  '11 - Inngående mva 15 % (næringsmidler)':
    '11 - Input VAT 15% (foodstuffs)',
  '12 - Inngående mva 11,11 % (råfisk)': '12 - Input VAT 11.11% (raw fish)',
  'Antall døgn/dager': 'Number of 24 h periods/days',
  'Begrunnelse (bokføringsforskriften § 5-12)':
    'Reason (Bookkeeping Regulation § 5-12)',
  'Begrunnelse for reversering (minst 10 tegn, lagres på bilaget)':
    'Reason for reversal (at least 10 characters, saved on the voucher)',
  'Begrunnelsen må være minst 10 tegn.':
    'The reason must be at least 10 characters.',
  'Bekreft bokføring': 'Confirm posting',
  'Bekreft utbetaling': 'Confirm payout',
  Bokføringsbilag: 'Posting voucher',
  Bokføringsdato: 'Posting date',
  'Bruttobeløp (kr)': 'Gross amount (NOK)',
  'ENK kjørebok (konto 7080 / 2060)': 'ENK mileage log (account 7080 / 2060)',
  'Formål / beskrivelse': 'Purpose / description',
  'Fyll ut både navn og tittel på kjøreboken.':
    'Enter both driver name and title for the mileage log.',
  'Fyll ut både navn og tittel.': 'Enter both claimant name and title.',
  'Godkjent av': 'Approved by',
  'Grensen på 6 000 km er nådd for denne bilen. Bilen regnes nå som yrkesbil, og videre kjøring kan ikke bokføres etter kilometersats.':
    'The 6,000 km limit has been reached for this vehicle. It is now classified as a business vehicle and further driving cannot be posted at the mileage rate.',
  'Kilometergodtgjørelse privat bil (inkl. elbil)':
    'Mileage allowance private car (incl. EV)',
  'Kjøreboken er lagret som utkast. Bokfør den i listen over.':
    'The mileage log has been saved as a draft. Post it from the list above.',
  'Kjørebokføringer (ENK)': 'Mileage log entries (ENK)',
  'Kundemøte / befaring': 'Client meeting / site inspection',
  'Kunne ikke hente reiseregninger og kjørebok.':
    'Could not load travel claims and mileage log.',
  'Kunne ikke hente satser for valgt år.':
    'Could not load rates for the selected year.',
  'Kunne ikke lagre kjørebok.': 'Could not save the mileage log.',
  'Kunne ikke lagre.': 'Could not save.',
  'Måltidstrekk (prosent av diettsats)':
    'Meal deductions (percentage of per diem rate)',
  'Oppgi en gyldig valutakurs over 0, eller la feltet stå tomt for Norges Bank.':
    'Enter a valid exchange rate above 0, or leave blank to use Norges Bank.',
  'Oppgi et gyldig antall kilometer over 0 på hver kjøretur.':
    'Enter a valid number of kilometres above 0 on each trip.',
  'Oppgi et gyldig antall kilometer over 0 på kjørelinjen.':
    'Enter a valid number of kilometres above 0 on the mileage line.',
  'Oppgi et gyldig beløp over 0 på utleggslinjen.':
    'Enter a valid amount above 0 on the expense line.',
  'Opprett et selskap før du bruker reise og kjørebok.':
    'Create a company before using travel claims and mileage logs.',
  Reisemål: 'Destination',
  'Reisemål / utenlandsdiett': 'Destination / foreign per diem',
  'Trekkes før fordeling': 'Deducted before split',
  'Utbetaling via lønn': 'Payout via payroll',
  'Utkastet er lagret. Godkjenn eller bokfør det i oversikten over.':
    'The draft has been saved. Approve or post it in the overview above.',

  // =========================================================================
  // /timelister/: Timesheets redirect
  // =========================================================================
  'Timelister har flyttet til timelister.myntos.no | Myntos':
    'Timesheets have moved to timelister.myntos.no | Myntos',
  'Myntos Timelister': 'Myntos Timesheets',
  'Timelister har flyttet': 'Timesheets have moved',
  'Timelister og stempling er nå helt adskilt fra regnskapet på':
    'Timesheets and time clocking are now completely separate from the accounts at',
  ', slik at ansatte og innleide kan føre timer og bruke timeliste-KI uten innsyn i selskapets bøker.':
    ", so employees and contractors can log hours and use Timesheet AI without access to the company's books.",
  'Åpne timelister.myntos.no →': 'Open timelister.myntos.no →',
  'Skal du fakturere timer eller se prosjektlønnsomhet? Det ligger fortsatt under':
    'Need to invoice hours or view project profitability? That is still under',

  // =========================================================================
  // /timer/: Time tracking & projects
  // =========================================================================
  'Timelister og stempling ↗': 'Timesheets & time clock ↗',
  'Eksporter lønnsomhet (CSV)': 'Export profitability (CSV)',
  'Registrer timer og utlegg per prosjekt, følg fremdriften mot timebudsjettet og velg periode og poster som skal med i fakturautkastet.':
    'Log hours and expenses per project, track progress against the hour budget, and select the period and items to include in the invoice draft.',
  '0 t 00 min': '0 h 00 min',
  '7,5 eller 1:20': '7.5 or 1:20',
  'Opprett fakturautkast': 'Create invoice draft',
  'Velg periode': 'Select period',
  'Forrige måned': 'Previous month',
  'Denne måneden': 'This month',
  'Alle ufakturerte': 'All unbilled',
  'Fra-dato': 'From date',
  'Til-dato': 'To date',
  Gruppering: 'Grouping',
  'Totalt eks. mva': 'Total excl. VAT',
  'Poster du ikke velger, blir stående som ufakturerte.':
    'Items you do not select remain unbilled.',
  'Fakturautkast opprettet': 'Invoice draft created',
  'Åpne fakturautkast →': 'Open invoice draft →',
  'Henter timer og prosjekter …': 'Loading time entries and projects …',
  'Aktive prosjekter': 'Active projects',
  'Ufakturerte timer': 'Unbilled hours',
  'Ufakturert beløp eks. mva': 'Unbilled amount excl. VAT',
  'Fakturerte timer': 'Invoiced hours',
  'Rollen din lar deg se prosjekter, timeregistreringer og utlegg, men ikke registrere eller opprette fakturautkast.':
    'Your role lets you view projects, time entries, and expenses, but not log entries or create invoice drafts.',
  'Registrer timer': 'Log hours',
  '+ Nytt prosjekt': '+ New project',
  Aktivitet: 'Activity',
  'F.eks. Utvikling eller rådgivning': 'E.g. Development or advisory',
  'Timesats eks. mva': 'Hourly rate excl. VAT',
  'Fra prosjekt': 'From project',
  'Kort notat om arbeidet': 'Short note about the work',
  'Fakturerbar tid': 'Billable time',
  'Lagre timer': 'Save hours',
  'Nytt prosjekt': 'New project',
  Prosjektkode: 'Project code',
  'Auto (P-001 …)': 'Automatic (P-001 …)',
  'Standard timesats (kr)': 'Default hourly rate (NOK)',
  'F.eks. Nettside og integrasjon': 'E.g. Website and integration',
  '(kreves for fakturering)': '(required for invoicing)',
  'Avdeling / dimensjon': 'Department / dimension',
  Faktureringstype: 'Billing type',
  Timepris: 'Hourly',
  Fastpris: 'Fixed price',
  'Fastpris eks. mva (kr)': 'Fixed price excl. VAT (NOK)',
  'F.eks. 150000,00': 'E.g. 150000.00',
  'Fremdrift (%)': 'Progress (%)',
  Timebudsjett: 'Hour budget',
  'F.eks. 80': 'E.g. 80',
  'Kostnadsbudsjett (kr)': 'Cost budget (NOK)',
  'F.eks. 90000,00': 'E.g. 90000.00',
  'Overordnet prosjekt': 'Parent project',
  'Aktivt prosjekt': 'Active project',
  'Lagre prosjekt': 'Save project',
  Prosjekter: 'Projects',
  'Søk etter kode, prosjekt eller kunde …':
    'Search by code, project, or customer …',
  'Søk i prosjekter': 'Search projects',
  'Ingen prosjekter funnet. Opprett ditt første prosjekt i skjemaet over.':
    'No projects found. Create your first project using the form above.',
  Prosjektregnskap: 'Project accounting',
  'Prosjektlønnsomhet og WIP': 'Project profitability & WIP',
  'Inkluder underprosjekter': 'Include sub-projects',
  'A-konto fakturaer (fastpris)': 'On-account invoices (fixed price)',
  Andel: 'Share',
  Timeregistreringer: 'Time entries',
  'Filtrer etter prosjekt': 'Filter by project',
  'Vis kun ufakturerte': 'Show unbilled only',
  'Aktivitet og beskrivelse': 'Activity & description',
  'Ingen timeregistreringer å vise.': 'No time entries to display.',
  'Legg til utlegg til viderefakturering': 'Add billable expense',
  'Knytt prosjektkostnader (eventuelt med påslag) til et prosjekt, så blir de med i fakturautkastet sammen med timene.':
    'Attach project costs (optionally with markup) to a project so they are included in the invoice draft alongside logged hours.',
  'F.eks. Reiseutlegg eller programvarelisens':
    'E.g. Travel expense or software licence',
  'Kostpris eks. mva (kr)': 'Cost price excl. VAT (NOK)',
  'Påslag (%)': 'Markup (%)',
  'Valgfri bilagskobling': 'Optional voucher link',
  'Legg til utlegg': 'Add expense',
  'Utlegg til viderefakturering': 'Billable expenses',
  Påslag: 'Markup',
  'Til kunde': 'To customer',
  'Ingen utlegg registrert for viderefakturering ennå.':
    'No billable expenses recorded yet.',
  'Fakturer a-konto (fastpris)': 'Invoice on account (fixed price)',
  'Beregn ut fra': 'Calculate from',
  'Prosentandel av fastpris (%)': 'Percentage of fixed price (%)',
  'Eksakt beløp eks. mva (kr)': 'Exact amount excl. VAT (NOK)',
  'Prosentandel (%)': 'Percentage (%)',
  'F.eks. 30': 'E.g. 30',
  'F.eks. 50000,00': 'E.g. 50000.00',
  'F.eks. Milepæl 1 – leveranse': 'E.g. Milestone 1 – delivery',
  'Oppdater fremdrift (%) automatisk': 'Update progress (%) automatically',
  'Tillat å overstige gjenstående kontraktsverdi':
    'Allow exceeding remaining contract value',
  'Opprett a-konto fakturautkast →': 'Create on-account invoice draft →',

  // Dynamic strings for /timer/ & lib/timelister.ts
  'Alle prosjekter': 'All projects',
  'Skjul prosjektskjema': 'Hide project form',
  'Oppdater prosjekt': 'Update project',
  'Fakturert inntekt (utstedt)': 'Invoiced revenue (issued)',
  'Opptjent ikke fakturert (WIP)': 'Earned unbilled (WIP)',
  'Direkte kostnader': 'Direct costs',
  Dekningsbidrag: 'Gross profit',
  Deaktivert: 'Disabled',
  'Ufakturert eks. mva': 'Unbilled excl. VAT',
  'Ufakturerte utlegg': 'Unbilled expenses',
  'Fakturer a-konto →': 'Invoice on account →',
  'Grupper per aktivitet': 'Group by activity',
  'En linje per registrering': 'One line per entry',
  'Opprett fakturautkast →': 'Create invoice draft →',
  'Ikke fakturerbar': 'Non-billable',
  Ufakturert: 'Unbilled',
  Normaltid: 'Normal hours',
  'Overtid 50 %': 'Overtime 50%',
  'Overtid 100 %': 'Overtime 100%',
  'Kveld/helg': 'Evening/weekend',
  Innsendt: 'Submitted',
  Avvist: 'Rejected',
  'Overført til lønn': 'Transferred to payroll',
  'Fastpris eks. mva må være 0 eller høyere.':
    'Fixed price excl. VAT must be 0 or higher.',
  'Fremdrift (%) må være mellom 0 og 100.':
    'Progress (%) must be between 0 and 100.',
  'Gjenstående kontraktsverdi': 'Remaining contract value',
  'Gjenstående kostnadsbudsjett': 'Remaining cost budget',
  'Ingen dimensjon': 'No dimension',
  'Ingen kunde valgt': 'No customer selected',
  'Ingen overordnet prosjekt': 'No parent project',
  'Intern lønnskostnad': 'Internal labour cost',
  'Kostnadsbudsjett (kr) må være et tall større enn 0, eller tomt.':
    'Cost budget (NOK) must be a number greater than 0, or blank.',
  'Kunne ikke eksportere prosjektlønnsomhet.':
    'Could not export project profitability.',
  'Kunne ikke hente prosjektlønnsomhet.':
    'Could not load project profitability.',
  'Kunne ikke hente timer og prosjekter.':
    'Could not load time entries and projects.',
  'Kunne ikke lagre prosjektet.': 'Could not save the project.',
  'Kunne ikke lagre timeregistreringen.': 'Could not save the time entry.',
  'Kunne ikke legge til utlegget.': 'Could not add the expense.',
  'Kunne ikke oppdatere prosjektet.': 'Could not update the project.',
  'Kunne ikke opprette a-konto fakturautkast.':
    'Could not create the on-account invoice draft.',
  'Kunne ikke opprette fakturautkast.': 'Could not create the invoice draft.',
  'Kunne ikke slette prosjektet.': 'Could not delete the project.',
  'Kunne ikke slette timeregistreringen.': 'Could not delete the time entry.',
  'Kunne ikke slette utlegget.': 'Could not delete the expense.',
  Lønnsomhet: 'Profitability',
  'Mangler fastprisbeløp': 'Missing fixed price amount',
  'Opprett et aktivt prosjekt først': 'Create an active project first',
  'Påslag må være 0 eller høyere.': 'Markup must be 0 or higher.',
  'Skriv en gyldig kostpris eks. mva (større enn 0).':
    'Enter a valid cost price excl. VAT (greater than 0).',
  'Skriv en gyldig prosentandel mellom 0 og 100.':
    'Enter a valid percentage between 0 and 100.',
  'Skriv en gyldig standard timesats (for eksempel 1250,00).':
    'Enter a valid default hourly rate (e.g. 1250.00).',
  'Skriv en gyldig timesats eller la feltet stå tomt.':
    'Enter a valid hourly rate or leave the field blank.',
  'Skriv et gyldig antall timer (større enn 0, maks 24).':
    'Enter a valid number of hours (greater than 0, max 24).',
  'Skriv et gyldig beløp eks. mva større enn 0.':
    'Enter a valid amount excl. VAT greater than 0.',
  'Timebudsjett må være et tall større enn 0, eller tomt.':
    'Hour budget must be a number greater than 0, or blank.',
  'Velg et aktivt prosjekt først.': 'Select an active project first.',
  'Velg kunde på prosjektet for å opprette fakturautkast.':
    'Select a customer on the project to create an invoice draft.',

  // =========================================================================
  // /vaktplan/: Shifts & capacity
  // =========================================================================
  'Lønn og ansatte': 'Payroll & employees',
  'Sett opp ukentlige vaktplaner med estimert bemanningskostnad, håndter forespørsler om vaktbytte, og planlegg konsulentkapasitet på tvers av prosjekter med varsel ved overbooking.':
    'Build weekly shift schedules with estimated staffing cost, handle shift swap requests, and plan consultant capacity across projects with overbooking alerts.',
  'Henter vaktplan og kapasitetsoversikt …':
    'Loading shift schedule and capacity overview …',
  'Nøkkeltall for vaktplan og kapasitet': 'Shift schedule & capacity key figures',
  'Planlagte timer (uke)': 'Planned hours (week)',
  'Estimert bemanningskostnad': 'Estimated staffing cost',
  'Ledige vakter': 'Open shifts',
  'Overbookede konsulentuker': 'Overbooked consultant weeks',
  'Rollen din lar deg se vaktplan, vaktbytter og kapasitetsoversikt, men ikke endre dem.':
    'Your role lets you view the shift schedule, shift swaps, and capacity overview, but not edit them.',
  'Ukentlig vaktplan': 'Weekly shift schedule',
  'Forrige uke': 'Previous week',
  'Denne uken': 'This week',
  'Neste uke': 'Next week',
  'Publiser utkast for uken': 'Publish drafts for the week',
  '+ Ny vakt': '+ New shift',
  'Ny vakt': 'New shift',
  'Ansatt (tom = ledig vakt)': 'Employee (blank = open shift)',
  'Rolle / vakt': 'Role / shift',
  'F.eks. Dagvakt / Barista': 'E.g. Day shift / Barista',
  Starttid: 'Start time',
  Sluttid: 'End time',
  'Pause (min)': 'Break (min)',
  'Estimert timekostnad (kr)': 'Estimated hourly cost (NOK)',
  'Auto fra lønn/timer': 'Auto from payroll/hours',
  'Beregnet arbeidstid: 7,50 timer': 'Calculated working hours: 7.50 hours',
  'Legg til vakt': 'Add shift',
  'Registrer vaktbytte': 'Request shift swap',
  Vakt: 'Shift',
  'Overtakende ansatt (valgfritt)': 'Replacement employee (optional)',
  'F.eks. legetime eller bytte med kollega':
    'E.g. doctor appointment or swap with colleague',
  'Send bytteforespørsel': 'Send swap request',
  'Forespørsler om vaktbytte': 'Shift swap requests',
  'Godkjenning oppdaterer vakten automatisk til overtakende ansatt (eller gjør den ledig hvis ingen erstatter er valgt).':
    'Approval automatically reassigns the shift to the replacement employee (or marks it open if no replacement is selected).',
  'Fra ansatt': 'From employee',
  'Til ansatt': 'To employee',
  'Ingen forespørsler om vaktbytte ennå.': 'No shift swap requests yet.',
  'Kapasitetsplanlegging (konsulenter)': 'Capacity planning (consultants)',
  'Fordel konsulenttimer per prosjekt og uke mot normal ukekapasitet (fra Timer eller 37,5 t/uke). Celler over 100 % markeres som overbooket.':
    'Allocate consultant hours per project and week against normal weekly capacity (from Time tracking or 37.5 h/week). Cells above 100% are flagged as overbooked.',
  'Ingen aktive ansatte registrert ennå. Opprett ansatte under':
    'No active employees registered yet. Create employees under',
  'og prosjekter under': 'and projects under',
  'Alloker konsulenttimer til prosjekt': 'Allocate consultant hours to project',
  'Uke (mandag)': 'Week (Monday)',
  'Allokerte timer': 'Allocated hours',
  'F.eks. leveranse fase 1': 'E.g. delivery phase 1',
  'Lagre allokering': 'Save allocation',

  // Dynamic strings for /vaktplan/ & lib/erp.ts
  'Skjul vakt-skjema': 'Hide shift form',
  'Ledig vakt (ikke tildelt)': 'Open shift (unassigned)',
  'Ledig vakt': 'Open shift',
  'Velges ved godkjenning': 'Chosen on approval',
  'Ugyldig klokkeslett eller pause': 'Invalid time or break',
  Publisert: 'Published',
  'Bytte ønsket': 'Swap requested',
  Avlyst: 'Cancelled',
  Avlys: 'Cancel',
  'Ledig / ikke valgt': 'Open / not selected',
  'Konsulent (normaltid)': 'Consultant (normal hours)',
  'Vakten er lagt til i vaktplanen.': 'The shift has been added to the schedule.',
  'Ressursallokering er lagret.': 'Resource allocation has been saved.',
  'Forespørsel om vaktbytte er registrert.':
    'Shift swap request has been recorded.',
  'Godkjenn bytte': 'Approve swap',
  'Ingen vakter': 'No shifts',
  'Kunne ikke avlyse vakten.': 'Could not cancel the shift.',
  'Kunne ikke avslå bytte.': 'Could not reject the swap.',
  'Kunne ikke fjerne allokering.': 'Could not remove the allocation.',
  'Kunne ikke godkjenne bytte.': 'Could not approve the swap.',
  'Kunne ikke hente vaktplan.': 'Could not load the shift schedule.',
  'Kunne ikke lagre allokering.': 'Could not save the allocation.',
  'Kunne ikke opprette vakten.': 'Could not create the shift.',
  'Kunne ikke publisere vakter.': 'Could not publish shifts.',
  'Kunne ikke sende bytteforespørsel.': 'Could not submit the swap request.',
  'Kunne ikke slette vakten.': 'Could not delete the shift.',
  'Velg en tildelt vakt fra listen.': 'Select an assigned shift from the list.',
  'Velg tildelt vakt …': 'Select assigned shift …',

  // --- Dynamic UI strings across payroll, travel, time & HR ---
  'Overnatting på hybel uten kokemulighet / pensjonat / brakke':
    'Overnight in lodging without cooking facilities / guesthouse / barracks',
  'Overnatting på hybel med kokemulighet eller privat':
    'Overnight in lodging with cooking facilities or private',
  'Langtransportsjåfør (døgn)': 'Long-haul driver (per 24 h)',
  'Reisekostnad, ikke opplysningspliktig (billetter, hotell, bom)':
    'Travel expense, non-reportable (tickets, hotel, tolls)',
  'Diettkostnad, ikke opplysningspliktig (faktisk mat på reise)':
    'Meal expense, non-reportable (actual meals on travel)',
  'Reisekostnad, opplysningspliktig': 'Travel expense, reportable',
  'Bilgodtgjørelse, opplysningspliktig': 'Mileage allowance, reportable',
  'mangler underenhet': 'missing sub-unit',

  // --- /lonn/ year-to-date feriepenger adjustment ---
  'Etterberegn feriepenger for året': 'Recalculate holiday pay for the year',
  'Juster avsatte feriepenger for alle bokførte lønnskjøringer i året uten å reversere tidligere måneder. Endringen bokføres som ett bilag i lønnsjournalen og oppdaterer avstemming og neste års feriepengeoppgjør.':
    'Adjust accrued holiday pay for all posted payroll runs this year without reversing earlier months. The change is posted as a single voucher in the payroll journal and updates reconciliation and next year’s holiday pay settlement.',
  'Ny feriepengesats': 'New holiday pay rate',
  'Gjeldende satser (ansatte og innstillinger)': 'Current rates (employees and settings)',
  'F.eks. korrigert fra 10,2 % til 0 %': 'E.g. corrected from 10.2% to 0%',
  'Oppdater også standard feriepengesats for fremtidige lønnskjøringer':
    'Also update the default holiday pay rate for future payroll runs',
  'Forhåndsvis justering': 'Preview adjustment',
  'Bokfør feriepengejustering': 'Post holiday pay adjustment',
  'Avsatt hittil i år': 'Accrued year to date',
  'Grunnlag i år': 'Basis this year',
  'Avsatt nå': 'Accrued now',
  'Ny sats': 'New rate',
  'Ny avsetning': 'New accrual',
  Justering: 'Adjustment',
  'Justering feriepenger': 'Holiday pay adjustment',
  'Justering AGA på feriepenger': 'AGA on holiday pay adjustment',
  'Bilagslinjer (regnskapseffekt)': 'Voucher lines (accounting impact)',
  'Tidligere feriepengejusteringer i året': 'Previous holiday pay adjustments this year',
  'Begrunnelse for reversering': 'Reason for reversal',
  'Minst 5 tegn, f.eks. valgte feil feriepengesats':
    'At least 5 characters, e.g. selected the wrong holiday pay rate',
  'Oppgi et gyldig inntektsår (2020-2100).': 'Enter a valid income year (2020-2100).',
  'Klarte ikke å forhåndsvise feriepengejustering.':
    'Could not preview the holiday pay adjustment.',
  'Klarte ikke å bokføre feriepengejusteringen.':
    'Could not post the holiday pay adjustment.',
  'Klarte ikke å reversere feriepengejusteringen.':
    'Could not reverse the holiday pay adjustment.',
  'Oppgi en begrunnelse på minst 5 tegn.': 'Enter a reason of at least 5 characters.',
  'Lønnsinnstillingene er lagret. Vil du justere allerede bokførte lønnskjøringer i år? Bruk «Etterberegn feriepenger for året» nedenfor.':
    'Payroll settings saved. Want to adjust already-posted payroll runs this year? Use "Recalculate holiday pay for the year" below.',
  'Utbetal lønn via bank (PSD2)': 'Pay salary via bank (PSD2)',
  'Oppgi beløp manuelt (valgfritt)': 'Enter amounts manually (optional)',
  'Har du kjørt lønn i Myntos for denne måneden, hentes beløpene automatisk. Fyll bare inn her hvis lønnen ble ført i et annet program.':
    'If you ran payroll in Myntos for this month, the amounts are fetched automatically. Only fill in here if payroll was recorded in another program.',
  'Bruttolønn (kr)': 'Gross salary (NOK)',
  Automatisk: 'Automatic',
  'Forskuddstrekk (kr)': 'Withholding tax (NOK)',
  'Arbeidsgiveravgift (kr)': "Employer's NIC (NOK)",
  'Filtrer lønnskjøringer på år': 'Filter payroll runs by year',
  'Vis inaktive': 'Show inactive',
  'Inntektsår for skattekort': 'Income year for tax cards',
  'Vil du hente skattekort automatisk fra Skatteetaten? Sett opp en Altinn-systembruker med tilgang til «Skattekort til arbeidsgiver» under':
    'Want to fetch tax cards automatically from Skatteetaten? Set up an Altinn system user with access to "Skattekort til arbeidsgiver" under',
  'Innstillinger → Altinn-tilkobling': 'Settings → Altinn connection',
  'Lønnstype (A-melding)': 'Pay type (A-melding)',
  'Rapporteres som avlønningstype i A-meldingen. Velg «Timelønn» for timeansatte.':
    'Reported as remuneration type in the A-melding. Select "Hourly wage" for hourly staff.',
  'Sluttdato (valgfritt, ved avslutning)': 'End date (optional, when ending employment)',
  'La stå tomt for et aktivt arbeidsforhold. Når sluttdato er satt, rapporteres avslutningen i A-meldingen for sluttdatoens måned.':
    'Leave blank for an active employment. When an end date is set, the termination is reported in the A-melding for that month.',
  'Årsak til sluttdato (A-melding, valgfritt)': 'Reason for end date (A-melding, optional)',
  'Ingen årsak angitt (valgfritt)': 'No reason specified (optional)',
  'Arbeidstaker har sagt opp selv': 'Employee resigned',
  'Arbeidsgiver har sagt opp': 'Employer terminated',
  'Kontrakt, engasjement eller vikariat er utløpt': 'Contract or temporary engagement expired',
  'Endring i organisasjon eller internt jobbskifte': 'Organisational change or internal transfer',
  'Byttet lønnssystem eller regnskapsfører': 'Changed payroll system or accountant',
  'Arbeidsforholdet skulle aldri vært rapportert': 'Employment should never have been reported',
  'Fjern sluttdato': 'Clear end date',
  'Registrer reiseregninger, utlegg og ENK-kjørebok etter norske 2026- og 2027-satser, med bokføring i':
    'Record travel claims, expenses, and ENK mileage logs using Norwegian 2026 and 2027 rates, posted to',
  'Satser og satskalkulator (trekkfri sats vs. Statens reiseregulativ)':
    'Rates and rate calculator (tax-free rate vs. government travel rates)',
  'Merk: Satsene for valgt år er foreløpige og bygger på siste bekreftede år.':
    'Note: Rates for the selected year are provisional and based on the latest confirmed year.',
  'Statens reiseregulativ (5,71 kr/km)': 'Government travel rates (NOK 5.71/km)',
};

const PATTERNS: readonly PatternRule[] = [
  // --- Months & payroll period headings ---
  {
    pattern:
      /^(\d{1,2})\.\s+(Januar|Februar|Mars|April|Mai|Juni|Juli|August|September|Oktober|November|Desember)$/,
    replace: (_m, n, month) => `${n}. ${NB_MONTH_NAMES[month.toLowerCase()] ?? month}`,
  },
  {
    pattern:
      /^(Januar|Februar|Mars|April|Mai|Juni|Juli|August|September|Oktober|November|Desember)\s+(\d{4})(?:\s*\((erstatningsmelding|Feriepengeoppgjør|Halv skatt|Feriepengeoppgjør, Halv skatt)\))?$/,
    replace: (full) => translatePeriod(full),
  },

  // --- /amelding/ dynamic lines ---
  {
    pattern: /^(.+?) \/ mangler underenhet$/,
    replace: '$1 / missing sub-unit',
  },
  {
    pattern: /^[^,]+ \([\d.,]+ %, kode \S+\)(?:, [^,]+ \([\d.,]+ %, kode \S+\))*$/,
    replace: (full) =>
      full.replace(/\(([\d.,]+) %, kode ([^)]+)\)/g, (_m, pct, code) => `(${decDot(pct)}%, code ${code})`),
  },
  {
    pattern:
      /^(?:Fastlønn|Timelønn|Overtidsgodtgjørelse|Bonus|Provisjon|Annen trekkpliktig lønn|Trekk i lønn for ferie|Feriepenger|Kilometergodtgjørelse bil|Diett med overnatting|Diett uten overnatting|Ulegitimert nattillegg|Elektronisk kommunikasjon \(EKOM\)|Firmabil|Skattepliktig del av forsikring|Fri bolig|Styrehonorar \/ godtgjørelse i verv|Honorar \/ frilanser \/ provisjon)(?: \([\d.,]+ (?:km|t)\))?(?: \[trekkfri\])?: .+$/,
    replace: (full) =>
      full.replace(
        /(Fastlønn|Timelønn|Overtidsgodtgjørelse|Bonus|Provisjon|Annen trekkpliktig lønn|Trekk i lønn for ferie|Feriepenger|Kilometergodtgjørelse bil|Diett med overnatting|Diett uten overnatting|Ulegitimert nattillegg|Elektronisk kommunikasjon \(EKOM\)|Firmabil|Skattepliktig del av forsikring|Fri bolig|Styrehonorar \/ godtgjørelse i verv|Honorar \/ frilanser \/ provisjon)(?: \(([\d.,]+) (km|t)\))?( \[trekkfri\])?:/g,
        (_m, label, qty, unit, taxFree) => {
          const enLabel = INCOME_DESC_EN[label] ?? label;
          const enQty = qty ? ` (${decDot(qty)} ${unit === 't' ? 'h' : unit})` : '';
          const enTax = taxFree ? ' [tax-free]' : '';
          return `${enLabel}${enQty}${enTax}:`;
        },
      ),
  },
  {
    pattern: /^(.+?) \(etter NAV-refusjon AGA -(.+?)\)$/,
    replace: '$1 (after NAV refund AGA -$2)',
  },
  {
    pattern: /^(Sykepenger|Foreldrepenger|Pleiepenger) \(konto (\d+)\)$/,
    replace: (_m, kind, acc) => `${YTELSE_EN[kind] ?? kind} (account ${acc})`,
  },
  {
    pattern: /^(.+?) \(konto (.+?)\)$/,
    replace: '$1 (account $2)',
  },
  {
    pattern:
      /^Brutto: (.+?) · Forskuddstrekk: (.+?) · AGA: (.+?) · Ansatte: (\d+)(?: · Forsendelse: (.+))?$/,
    replace: (_m, gross, tax, aga, emp, ship) =>
      `Gross: ${gross} · Withholding tax: ${tax} · AGA: ${aga} · Employees: ${emp}` +
      (ship ? ` · Submission: ${ship}` : ''),
  },
  {
    pattern: /^Kontonummer Skatteetaten: (.+)$/,
    replace: 'Skatteetaten bank account: $1',
  },
  {
    pattern: /^Forskuddstrekk KID: (.+?)(?: \(forfall (.+?)\))?$/,
    replace: (_m, kid, due) =>
      `Withholding tax KID: ${kid === 'Venter på A03' ? 'Awaiting A03' : kid}` +
      (due ? ` (due ${translateDateSegment(due)})` : ''),
  },
  {
    pattern: /^AGA KID: (.+?)(?: \(forfall (.+?)\))?$/,
    replace: (_m, kid, due) =>
      `AGA KID: ${kid === 'Venter på A03' ? 'Awaiting A03' : kid}` +
      (due ? ` (due ${translateDateSegment(due)})` : ''),
  },
  {
    pattern: /^Hentet A03-tilbakemelding for (.+)\.$/,
    replace: 'Fetched A03 receipt for $1.',
  },
  {
    pattern: /^Henter A03-tilbakemelding for (.+) fra Skatteetaten …$/,
    replace: 'Fetching A03 receipt for $1 from Skatteetaten …',
  },
  {
    pattern: /^A-melding for (.+) er sendt til Skatteetaten\. A03-tilbakemelding hentes automatisk\.$/,
    replace: 'A-melding for $1 has been submitted to Skatteetaten. The A03 receipt is being fetched automatically.',
  },
  {
    pattern: /^A-melding for (.+) ble avvist av Skatteetaten\. Se tilbakemeldingen under\.$/,
    replace: 'A-melding for $1 was rejected by Skatteetaten. Review the feedback below.',
  },
  {
    pattern: /^A03-tilbakemeldingen for (.+) er ikke klar ennå\. Bruk «Oppdater status \(A03\)» igjen om litt\.$/,
    replace: 'The A03 receipt for $1 is not ready yet. Click "Refresh status (A03)" again in a moment.',
  },
  {
    pattern: /^Bekreftet levert hos Skatteetaten via A07 \(frist\/dato (.+?)\)\.$/,
    replace: (_m, d) => `Confirmed delivered to Skatteetaten via A07 (due/date ${translateDateSegment(d)}).`,
  },
  {
    pattern: /^Registrert som sendt fra et annet program (.+?)\.$/,
    replace: (_m, d) => `Recorded as submitted from another program on ${translateDateSegment(d)}.`,
  },
  {
    pattern: /^Bekreftet via A07 fra Skatteetaten \(ref\. (.+?)\)$/,
    replace: 'Confirmed via A07 from Skatteetaten (ref. $1)',
  },
  {
    pattern: /^Merket a-melding for (.+?) som sendt fra et annet program\.$/,
    replace: 'Marked A-melding for $1 as submitted from another program.',
  },
  {
    pattern: /^Angret merking for (.+?)\.$/,
    replace: 'Withdrew mark for $1.',
  },
  {
    pattern:
      /^Hentet A07 fra Skatteetaten\. Tallene stemmer mot regnskapet \(0,00 kr avvik\), og (\d+) tidligere måned(?:er)? ble bekreftet\.$/,
    replace: (_m, n) =>
      `Fetched A07 from Skatteetaten. Figures match the ledger (NOK 0.00 discrepancy), and ${n} earlier ${n === '1' ? 'month was' : 'months were'} confirmed.`,
  },
  {
    pattern:
      /^Hentet A07 fra Skatteetaten og bekreftet (\d+) tidligere måned(?:er)?\. Se avvikene som er markert under\.$/,
    replace: (_m, n) =>
      `Fetched A07 from Skatteetaten and confirmed ${n} earlier ${n === '1' ? 'month' : 'months'}. Review the discrepancies highlighted below.`,
  },
  {
    pattern: /^A-melding for (.+?) er sendt til Skatteetaten \(status: (.+?)\)\.$/,
    replace: (_m, period, st) =>
      `A-melding for ${period} has been submitted to Skatteetaten (status: ${EXACT[st] ?? st}).`,
  },
  {
    pattern:
      /^(Offisiell A07-avstemmingsrapport fra Skatteetaten|Godkjente a-meldinger lagret i Myntos \(hent A07 for offisiell bekreftelse\))(?: \(ref\. (.+?)\))?\.$/,
    replace: (_m, src, ref) => `${EXACT[src] ?? src}${ref ? ` (ref. ${ref})` : ''}.`,
  },
  {
    pattern: /^(.+?) · Sone ([1-5]a?) \(oppdateres\)$/,
    replace: '$1 · Zone $2 (will update)',
  },
  {
    pattern: /^(.+?) · Sone ([1-5]a?)$/,
    replace: '$1 · Zone $2',
  },
  {
    pattern: /^Sone ([1-5]a?) \(oppdateres\)$/,
    replace: 'Zone $1 (will update)',
  },
  {
    pattern: /^Sone ([1-5]a?)$/,
    replace: 'Zone $1',
  },
  {
    pattern: /^(.+?) \(oppdateres\)$/,
    replace: '$1 (will update)',
  },
  {
    pattern: /^(\d+) nye · (\d+) eksisterer$/,
    replace: '$1 new · $2 existing',
  },
  {
    pattern:
      /^(Januar|Februar|Mars|April|Mai|Juni|Juli|August|September|Oktober|November|Desember)\u2013(januar|februar|mars|april|mai|juni|juli|august|september|oktober|november|desember) (\d{4})$/,
    replace: (_m, m1, m2, yr) =>
      `${NB_MONTH_NAMES[m1.toLowerCase()] ?? m1}\u2013${NB_MONTH_NAMES[m2.toLowerCase()] ?? m2} ${yr}`,
  },
  {
    pattern:
      /^Forhåndsvisning klar fra PDF \((.+)\)\. Kontroller tallene før du importerer\.$/,
    replace: (_m, period) =>
      `Preview ready from PDF (${translatePeriod(period)}). Review the figures before importing.`,
  },
  {
    pattern:
      /^Forhåndsvisning klar: (\d+) nye ansatte og (\d+) nye arbeidsforhold\. Kontroller tallene før du importerer\.$/,
    replace:
      'Preview ready: $1 new employees and $2 new employments. Review the figures before importing.',
  },
  {
    pattern:
      /^Import fullført: (\d+) nye ansatte, (\d+) nye arbeidsforhold, og A07-avstemmingsgrunnlaget er lagret\.$/,
    replace:
      'Import complete: $1 new employees, $2 new employments, and the A07 reconciliation baseline has been saved.',
  },
  {
    pattern: /^Import fullført: (\d+) nye ansatte, (\d+) nye arbeidsforhold\.$/,
    replace: 'Import complete: $1 new employees, $2 new employments.',
  },

  // --- /lonn/ dynamic lines ---
  {
    pattern: /^(Sone [^·]+) · Sats (.+)$/,
    replace: (_m, zone, rate) =>
      `${AGA_ZONES_EN[zone] ?? zone.replace(/^Sone /, 'Zone ')} · Rate ${decDot(rate).replace(/\s+%/g, '%')}`,
  },
  {
    pattern: /^Tabell (\S+)(?: \/ ([\d.,]+) %)?(?: \((\d{4})\))?$/,
    replace: (_m, tbl, pct, yr) =>
      `Table ${tbl}${pct ? ` / ${decDot(pct)}%` : ''}${yr ? ` (${yr})` : ''}`,
  },
  {
    pattern: /^Prosentkort ([\d.,]+) %(?: \((\d{4})\))?$/,
    replace: (_m, pct, yr) => `Percentage card ${decDot(pct)}%${yr ? ` (${yr})` : ''}`,
  },
  {
    pattern: /^Frikort \((.+?) kr\)(?: \((\d{4})\))?$/,
    replace: (_m, amt, yr) => `Tax-free card (NOK ${amt})${yr ? ` (${yr})` : ''}`,
  },
  {
    pattern: /^Kildeskatt ([\d.,]+) %(?: \((\d{4})\))?$/,
    replace: (_m, pct, yr) => `PAYE ${decDot(pct)}%${yr ? ` (${yr})` : ''}`,
  },
  {
    pattern:
      /^Beregnet (\d{4}) firmabilfordel: (.+?)\/mnd \(30 % inntil ([\d ]+ kr) \+ 20 % over\)\. La feltet stå tomt for automatisk beregning per lønnsår\.$/,
    replace: (_m, yr, amt, bracket) =>
      `Estimated ${yr} company car benefit: ${amt}/month (30% up to NOK ${bracket.replace(/\s*kr$/, '').replace(/\s+/g, ',')} + 20% above). Leave blank for automatic calculation per payroll year.`,
  },
  {
    pattern:
      /^Beregnet (\d{4}) firmabilfordel: (.+?)\/mnd \(20 % av listepris \+ ([\d ]+ kr)\/år for (.+?)\)\. La feltet stå tomt for automatisk beregning per lønnsår\.$/,
    replace: (_m, yr, amt, surcharge, fuel) => {
      const fuelEn: Record<string, string> = {
        'Elbil / hydrogen': 'Electric / hydrogen',
        'Ladbar hybrid (PHEV)': 'Plug-in hybrid (PHEV)',
        Diesel: 'Diesel',
        Bensin: 'Petrol',
      };
      const nok = surcharge.replace(/\s*kr$/, '').replace(/\s+/g, ',');
      return `Estimated ${yr} company car benefit: ${amt}/month (20% of list price + NOK ${nok}/year for ${fuelEn[fuel] ?? fuel}). Leave blank for automatic calculation per payroll year.`;
    },
  },
  {
    pattern:
      /^(.+?) har firmabil \(«(.+?)»\) uten registrert drivlinje: tidligere lagret månedlig verdi \(([^ ]+) kr\) er beholdt for (\d{4})\. Velg drivlinje \(elbil, ladbar hybrid, diesel eller bensin\) under Naturalytelser for riktig (\d{4})-beregning\.$/,
    replace:
      '$1 has a company car ("$2") without a registered drivetrain: the previously stored monthly value ($3 NOK) was kept for $4. Select a drivetrain (electric, plug-in hybrid, diesel, or petrol) under Benefits in kind for accurate $5 calculation.',
  },
  {
    pattern:
      /^Satser for naturalytelser \(firmabil\/EKOM\) for (\d{4}) er ikke bekreftet ennå; foreløpige (\d{4})-satser er brukt\.$/,
    replace:
      'Rates for benefits in kind (company car/EKOM) for $1 are not confirmed yet; provisional $2 rates were used.',
  },
  {
    pattern: /^Koblet: (.+)$/,
    replace: 'Linked: $1',
  },
  {
    pattern: /^Bruker #(\d+)$/,
    replace: 'User #$1',
  },
  {
    pattern: /^(.+?)\/mnd \(([\d.,]+) %, fra (.+?), kode (\d+)\)$/,
    replace: (_m, sal, fte, startDate, code) =>
      `${sal}/month (${decDot(fte)}%, from ${translateDateSegment(startDate)}, code ${code})`,
  },
  {
    pattern: /^(.+?)\/mnd \(([\d.,]+) %, kode (\d+)\)$/,
    replace: (_m, sal, fte, code) => `${sal}/month (${decDot(fte)}%, code ${code})`,
  },
  {
    pattern: /^([\d.,]+) % av brutto$/,
    replace: (_m, pct) => `${decDot(pct)}% of gross`,
  },
  {
    pattern: /^(.+?) \/ rest (.+)$/,
    replace: '$1 / remaining $2',
  },
  {
    pattern: /^Trukket (.+)$/,
    replace: 'Deducted $1',
  },
  {
    pattern: /^(AGA|Uten AGA) · (FP|Uten FP) · (Skattepliktig|Skattefri)$/,
    replace: (_m, aga, fp, tax) =>
      `${aga === 'AGA' ? 'AGA' : 'No AGA'} · ${fp === 'FP' ? 'Holiday pay' : 'No holiday pay'} · ${tax === 'Skattepliktig' ? 'Taxable' : 'Tax-free'}`,
  },
  {
    pattern: /^Forhåndsvisning: (.+?) \(utbetaling (.+?)\)$/,
    replace: (_m, period, payday) => `Preview: ${translatePeriod(period)} (payday ${payday})`,
  },
  {
    pattern:
      /^Forskuddstrekk forfaller (.+?) \(til konto (.+?)\)\. Arbeidsgiveravgift forfaller (.+?)\.$/,
    replace: "Withholding tax due $1 (to account $2). Employer's NIC (AGA) due $3.",
  },
  {
    pattern:
      /^Utbetalingsdato: (.+?) · Frist forskuddstrekk: (.+?) \(konto (.+?)\) · Frist AGA: (.+)$/,
    replace: 'Payday: $1 · Withholding tax due: $2 (account $3) · AGA due: $4',
  },
  {
    pattern:
      /^(Bruttolønn|Forskuddstrekk|Nettolønn|AGA|Feriepenger avsatt|OTP|Reise \/ utlegg|Naturalytelser|Faste trekk): (.+)$/,
    replace: (_m, label, val) => `${RUN_SUMMARY_LABELS_EN[label] ?? label}: ${val}`,
  },
  {
    pattern: /^Inkluderte reiseregninger: (.+)$/,
    replace: 'Included travel claims: $1',
  },
  {
    pattern: /^Reverseringsbegrunnelse: (.+)$/,
    replace: 'Reversal reason: $1',
  },
  {
    pattern: /^Lønnskjøringen for (.+?) er bokført i journal LONN\.$/,
    replace: (_m, period) => `Payroll run for ${translatePeriod(period)} has been posted to journal LONN.`,
  },
  {
    pattern: /^Reverser lønnskjøring for (.+)$/,
    replace: (_m, period) => `Reverse payroll run for ${translatePeriod(period)}`,
  },
  {
    pattern: /^Skattekort for (.+)$/,
    replace: 'Tax card for $1',
  },
  {
    pattern: /^Nytt arbeidsforhold for (.+)$/,
    replace: 'New employment for $1',
  },
  {
    pattern: /^Endre arbeidsforhold for (.+)$/,
    replace: 'Edit employment for $1',
  },
  {
    pattern: /^Juster utkast for (.+)$/,
    replace: (_m, period) => `Adjust draft for ${translatePeriod(period)}`,
  },
  {
    pattern: /^Oppdaterte utkastet for (.+)\.$/,
    replace: (_m, period) => `Updated draft for ${translatePeriod(period)}.`,
  },
  {
    pattern: /^Inkluderer (\d+) variable linjer \(beholdes\)$/,
    replace: 'Includes $1 variable lines (kept)',
  },
  {
    pattern:
      /^Ingen ansatte har arbeidsforhold som dekker (.+?) \(tidligste startdato er (.+?)\)\. Oppdater startdatoen på arbeidsforholdet for å registrere tidligere måneder\.$/,
    replace: (_m, period, earliest) =>
      `No employees have an employment covering ${translatePeriod(period)} (earliest start date is ${earliest}). Update the start date on the employment to register previous months.`,
  },
  {
    pattern:
      /^Oppgi et gyldig beløp i kroner for (grunnlønn|bonus|feriepenger) for (.+?), for eksempel 45 000 eller 45000,00\.$/,
    replace: (_m, field, name) => {
      const enField =
        field === 'grunnlønn' ? 'base salary' : field === 'bonus' ? 'bonus' : 'holiday pay';
      return `Enter a valid amount in NOK for ${enField} for ${name}, for example 45 000 or 45000.00.`;
    },
  },
  {
    pattern: /^Grunnlønn denne måneden for (.+)$/,
    replace: 'Base salary this month for $1',
  },
  {
    pattern: /^Grunnlønn for (.+)$/,
    replace: 'Base salary for $1',
  },
  {
    pattern: /^Bonus for (.+)$/,
    replace: 'Bonus for $1',
  },
  {
    pattern: /^Feriepenger utbetalt for (.+)$/,
    replace: 'Holiday pay paid for $1',
  },
  {
    pattern: /^Ekstra skattetrekk i kroner for (.+) må være 0 eller høyere\.$/,
    replace: 'Extra tax withholding in NOK for $1 must be 0 or higher.',
  },
  {
    pattern: /^Skattetrekk i kroner for (.+) må være 0 eller høyere\.$/,
    replace: 'Tax withheld in NOK for $1 must be 0 or higher.',
  },
  {
    pattern:
      /^Kan ikke kombinere «Skattetrekk denne måneden» og ekstra skattetrekk under Avansert for (.+)\.$/,
    replace:
      'Cannot combine "Tax withheld this month" and extra tax withholding under Advanced for $1.',
  },
  {
    pattern: /^Minimum skatteprosent for (.+) må være mellom 0 og 100 %\.$/,
    replace: 'Minimum tax rate for $1 must be between 0 and 100%.',
  },
  {
    pattern: /^Ekstra skattetrekk i kroner for (.+)$/,
    replace: 'Extra tax withholding in NOK for $1',
  },
  {
    pattern: /^Skattetrekk denne måneden i kroner for (.+)$/,
    replace: 'Tax withheld this month in NOK for $1',
  },
  {
    pattern: /^Skattetrekk i kroner for (.+)$/,
    replace: 'Tax withheld in NOK for $1',
  },
  {
    pattern: /^Minimum skatteprosent for (.+)$/,
    replace: 'Minimum tax rate for $1',
  },
  {
    pattern: /^inkl\. ekstra (.+)$/,
    replace: 'incl. extra $1',
  },
  {
    pattern: /^Fast: \+([\d\s,]+) kr\/mnd · Min\. ([\d,]+) %$/,
    replace: (_m, amt, pct) =>
      `Standing: +NOK ${decDot(amt).replace(/\s+/g, ',')}/mo · Min. ${decDot(pct)}%`,
  },
  {
    pattern: /^Fast: \+([\d\s,]+) kr\/mnd$/,
    replace: (_m, amt) => `Standing: +NOK ${decDot(amt).replace(/\s+/g, ',')}/mo`,
  },
  {
    pattern: /^Fast: Min\. ([\d,]+) % skatt$/,
    replace: (_m, pct) => `Standing: Min. ${decDot(pct)}% tax`,
  },
  {
    pattern: /^Fast: ([\d,]+) %$/,
    replace: (_m, pct) => `Standing: ${decDot(pct)}%`,
  },
  {
    pattern: /^Fast: ([\d\s,]+)$/,
    replace: (_m, amt) => `Standing: ${decDot(amt).replace(/\s+/g, ',')}`,
  },
  {
    pattern: /^\+([\d\s,]+) kr\/mnd · Min\. ([\d,]+) %$/,
    replace: (_m, amt, pct) =>
      `+NOK ${decDot(amt).replace(/\s+/g, ',')}/mo · Min. ${decDot(pct)}%`,
  },
  {
    pattern: /^\+([\d\s,]+) kr\/mnd$/,
    replace: (_m, amt) => `+NOK ${decDot(amt).replace(/\s+/g, ',')}/mo`,
  },
  {
    pattern: /^Min\. ([\d,]+) % skatt$/,
    replace: (_m, pct) => `Min. ${decDot(pct)}% tax`,
  },
  {
    pattern:
      /^Frivillig ekstra skattetrekk for (.+?) ble begrenset til ([\d.]+) kr \(totalt forskuddstrekk ([\d.]+) kr\) slik at utbetalt nettolønn ikke blir negativ\.$/,
    replace:
      'Voluntary extra tax withholding for $1 was capped at NOK $2 (total withholding tax NOK $3) so net pay does not go negative.',
  },
  {
    pattern: /^Koble bruker til ansattportal for (.+)$/,
    replace: 'Link user to employee portal for $1',
  },
  {
    pattern: /^Hentet skattekort for (\d+) ansatte for (\d{4}) fra Skatteetaten\.$/,
    replace: 'Fetched tax cards for $1 employees for $2 from Skatteetaten.',
  },
  {
    pattern: /^Opprettet utkast til lønnskjøring for (.+)\.$/,
    replace: (_m, period) => `Created draft payroll run for ${translatePeriod(period)}.`,
  },
  {
    pattern: /^Bokførte NAV-refusjonskrav #(\d+) på (.+?) \(redusert AGA (.+?)\)\.$/,
    replace: 'Posted NAV refund claim #$1 of $2 (reduced AGA $3).',
  },
  {
    pattern: /^Bokførte NAV-refusjonskrav på (.+?) \(redusert AGA (.+?)\)\.$/,
    replace: 'Posted NAV refund claim of $1 (reduced AGA $2).',
  },
  {
    pattern:
      /^(Sykepenger|Foreldrepenger|Pleiepenger): (.+?) til (.+?)(?: \(utbetalt (.+?)\))?(?: · Ref\. (.+))?$/,
    replace: (_m, kind, from, to, paid, ref) =>
      `${YTELSE_EN[kind] ?? kind}: ${from} to ${to}` +
      (paid ? ` (paid ${paid})` : '') +
      (ref ? ` · Ref. ${ref}` : ''),
  },
  {
    pattern:
      /^#(\d+) (.+?): (.+?) \((trekkfritt(?: .+?, trekkpliktig [^)]+)?)\) · (bokført på 2910|godkjent, bokføres i LONN) · (Ansatt: .+|Mangler ansattkobling \(koble til ansatt på \/reise\/ først\))$/,
    replace: (_m, num, head, amt, tax, booked, emp) => {
      const taxEn = tax
        .replace('trekkfritt', 'tax-free')
        .replace('trekkpliktig', 'taxable');
      const bookedEn = EXACT[booked] ?? booked;
      const empEn = emp.startsWith('Ansatt: ')
        ? `Employee: ${emp.slice('Ansatt: '.length)}`
        : (EXACT[emp] ?? emp);
      return `#${num} ${head}: ${amt} (${taxEn}) · ${bookedEn} · ${empEn}`;
    },
  },
  {
    pattern: /^Endre (.+)$/,
    replace: 'Edit $1',
  },

  // --- /fravaer/ dynamic lines ---
  {
    pattern: /^(\d+(?:,\d+)?) dag$/,
    replace: (_m, n) => `${decDot(n)} day`,
  },
  {
    pattern: /^(\d+(?:,\d+)?) dager$/,
    replace: (_m, n) => `${decDot(n)} days`,
  },
  {
    pattern: /^Dag (\d+)$/,
    replace: 'Day $1',
  },
  {
    pattern: /^Om (\d+) dager$/,
    replace: 'In $1 days',
  },
  {
    pattern: /^(\d+) d\. arbeidsgiver · (\d+) d\. NAV$/,
    replace: '$1 d. employer · $2 d. NAV',
  },
  {
    pattern: /^(\d+) d\. arbeidsgiverperiode$/,
    replace: '$1 d. employer period',
  },
  {
    pattern: /^(\d+) d\. NAV$/,
    replace: '$1 d. NAV',
  },
  {
    pattern:
      /^Første fraværsdag (.+?) · Sykmeldt til (.+?) · Arbeidsgiverperiode utløper (.+)$/,
    replace: 'First day of absence $1 · Sick leave until $2 · Employer period ends $3',
  },
  {
    pattern:
      /^(.+?) \((Forfalt i går|Frist i dag|Om 1 dag|Om \d+ dager|Forfalt for \d+ dager siden)\)$/,
    replace: (_m, date, rel) => {
      let relEn = rel;
      if (rel === 'Forfalt i går') relEn = 'Overdue since yesterday';
      else if (rel === 'Frist i dag') relEn = 'Due today';
      else if (rel === 'Om 1 dag') relEn = 'In 1 day';
      else if (/^Om (\d+) dager$/.test(rel)) relEn = rel.replace(/^Om (\d+) dager$/, 'In $1 days');
      else if (/^Forfalt for (\d+) dager siden$/.test(rel)) {
        relEn = rel.replace(/^Forfalt for (\d+) dager siden$/, 'Overdue by $1 days');
      }
      return `${date} (${relEn})`;
    },
  },
  {
    pattern: /^Oppdater feriekvote for (.+?) \((\d{4})\)$/,
    replace: 'Update holiday allowance for $1 ($2)',
  },
  {
    pattern: /^Avslå (.+?) for (.+)$/,
    replace: (_m, kind, name) => `Reject ${ABSENCE_KINDS_EN[kind] ?? kind} for ${name}`,
  },
  {
    pattern: /^Avslått: (.+)$/,
    replace: 'Rejected: $1',
  },
  {
    pattern: /^(.+?) – (.+?) \((\d+) kal\.d\.\)$/,
    replace: '$1 – $2 ($3 cal. days)',
  },
  {
    pattern: /^NAV-refusjonskrav #(\d+)$/,
    replace: 'NAV refund claim #$1',
  },
  {
    pattern: /^Godkjente fravær for (.+)\.$/,
    replace: 'Approved absence for $1.',
  },
  {
    pattern: /^Registrerte (.+?) \((\d+(?:,\d+)?) (dag|dager)\) for (.+)\.$/,
    replace: (_m, kind, n, unit, name) =>
      `Recorded ${ABSENCE_KINDS_EN[kind] ?? kind} (${decDot(n)} ${unit === 'dag' ? 'day' : 'days'}) for ${name}.`,
  },
  {
    pattern:
      /^Første fraværsdag (.+?)(?: · Arbeidsgiverperiode (.+?) – (.+?))?(?: · Sendt til NAV (.+))?$/,
    replace: (_m, d, agp1, agp2, sent) =>
      `First day of absence ${translateDateSegment(d)}` +
      (agp1 && agp2
        ? ` · Employer period ${translateDateSegment(agp1)} – ${translateDateSegment(agp2)}`
        : '') +
      (sent ? ` · Sent to NAV ${translateDateSegment(sent)}` : ''),
  },
  {
    pattern: /^Innrapportert månedsinntekt: (.+)$/,
    replace: 'Reported monthly income: $1',
  },
  {
    pattern: /^Beregnet \(§ 8-28\): (.+)$/,
    replace: 'Calculated (§ 8-28): $1',
  },
  {
    pattern: /^Refusjon til arbeidsgiver: (.+?)\/mnd$/,
    replace: 'Employer refund: $1/month',
  },
  {
    pattern: /^6G-tak: (.+?)\/mnd$/,
    replace: '6G cap: $1/month',
  },
  {
    pattern: /^Status for inntektsmelding #(\d+)$/,
    replace: 'Status for income report #$1',
  },
  {
    pattern: /^Oppdaterte status for inntektsmelding #(\d+)\.$/,
    replace: 'Updated status for income report #$1.',
  },
  {
    pattern: /^Opprettet utkast #(\d+) til NAV-inntektsmelding \((.+?)\/mnd\)\.$/,
    replace: 'Created draft #$1 for NAV income report ($2/month).',
  },
  {
    pattern:
      /^(.+?) · (Ferie|Egenmelding|Sykemelding|Omsorgsdager \(sykt barn\)|Foreldrepermisjon|Ulønnet permisjon|Avspasering) \(([\d.,]+) %\)$/,
    replace: (_m, name, kind, pct) =>
      `${name} · ${ABSENCE_KINDS_EN[kind] ?? kind} (${decDot(pct)}%)`,
  },
  {
    pattern:
      /^(Ferie|Egenmelding|Sykemelding|Omsorgsdager \(sykt barn\)|Foreldrepermisjon|Ulønnet permisjon|Avspasering) \(([\d.,]+) %\)$/,
    replace: (_m, kind, pct) => `${ABSENCE_KINDS_EN[kind] ?? kind} (${decDot(pct)}%)`,
  },
  {
    pattern:
      /^(Ferie|Egenmelding|Sykemelding|Omsorgsdager \(sykt barn\)|Foreldrepermisjon|Ulønnet permisjon|Avspasering): (.+?) – (.+)$/,
    replace: (_m, kind, d1, d2) => `${ABSENCE_KINDS_EN[kind] ?? kind}: ${d1} – ${d2}`,
  },
  {
    pattern:
      /^#(\d+) · (.+?) · (Sykepenger|Foreldrepenger|Svangerskapspenger|Pleiepenger|Pleiepenger i livets sluttfase|Opplæringspenger|Omsorgspenger)$/,
    replace: (_m, id, name, yt) => `#${id} · ${name} · ${YTELSE_EN[yt] ?? yt}`,
  },
  {
    pattern: /^(\d+) ikke importert$/,
    replace: '$1 not imported',
  },
  {
    pattern: /^(\d+) åpne$/,
    replace: '$1 open',
  },
  {
    pattern:
      /^Sist hentet fra NAV: (.+?)\. Digitale sykmeldinger kan importeres til fraværslisten og lastes ned som PDF\.$/,
    replace: (_m, d) =>
      `Last fetched from NAV: ${translateDateSegment(d)}. Digital sick notes can be imported to the absence list and downloaded as PDF.`,
  },
  {
    pattern:
      /^Sist hentet fra NAV: (.+?)\. Opprett ferdig utfylte utkast med ett klikk\.$/,
    replace: (_m, d) =>
      `Last fetched from NAV: ${translateDateSegment(d)}. Create pre-filled drafts in one click.`,
  },
  {
    pattern: /^Ikke koblet \((.+)\)$/,
    replace: 'Unmatched ($1)',
  },
  {
    pattern: /^Velg ansatt for sykmelding #(\d+)$/,
    replace: 'Select employee for sick note #$1',
  },
  {
    pattern: /^Velg ansatt for forespørsel #(\d+)$/,
    replace: 'Select employee for request #$1',
  },
  {
    pattern: /^Importerte sykmelding for (.+?) til fraværslisten\.$/,
    replace: 'Imported sick note for $1 to the absence list.',
  },
  {
    pattern: /^Inntektsdato (.+)$/,
    replace: (_m, d) => `Income date ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Opprettet utkast #(\d+) fra NAV-forespørsel \((.+?)\/mnd\)\.$/,
    replace: 'Created draft #$1 from NAV request ($2/month).',
  },
  {
    pattern: /^NAV A-inntekt \(3-måneders snitt\): (.+)$/,
    replace: 'NAV A-inntekt (3-month average): $1',
  },
  {
    pattern:
      /^Avvik mot Myntos-grunnlag \((.+?)\): (.+?)\. Du kan velge årsak til avvik før innsending\.$/,
    replace:
      'Difference from Myntos basis ($1): $2. You can select a reason for the difference before submitting.',
  },
  {
    pattern: /^Stemmer med Myntos-grunnlaget \((.+?), 0,00 kr avvik\)\.$/,
    replace: 'Matches the Myntos basis ($1, NOK 0.00 difference).',
  },
  {
    pattern: /^Myntos-grunnlag: (.+?)\.$/,
    replace: 'Myntos basis: $1.',
  },
  {
    pattern: /^Ansatt: (.+)$/,
    replace: 'Employee: $1',
  },
  {
    pattern: /^Månedsinntekt: (.+)$/,
    replace: 'Monthly income: $1',
  },
  {
    pattern: /^Refusjon: (.+?)\/mnd$/,
    replace: 'Refund: $1/month',
  },
  {
    pattern: /^NAV A-inntekt: (.+)$/,
    replace: 'NAV A-inntekt: $1',
  },
  {
    pattern: /^NAV A-inntekt \(3 mnd\): (.+)$/,
    replace: 'NAV A-inntekt (3 mo.): $1',
  },
  {
    pattern: /^Inntektsmelding #(\d+) ble sendt til NAV \((.+?)\)\.$/,
    replace: (_m, id, st) =>
      `Income report #${id} was submitted to NAV (${IM_STATUS_EN[st] ?? st}).`,
  },
  {
    pattern: /^Hentet A-inntekt-grunnlag fra NAV for inntektsmelding #(\d+)\.$/,
    replace: 'Fetched A-inntekt basis from NAV for income report #$1.',
  },
  {
    pattern: /^NAV-status for inntektsmelding #(\d+): (.+?)\.$/,
    replace: (_m, id, st) => `NAV status for income report #${id}: ${IM_STATUS_EN[st] ?? st}.`,
  },
  {
    pattern: /^Tilbakemelding fra NAV \(([^)]+)\): (.+)$/,
    replace: 'Feedback from NAV ($1): $2',
  },
  {
    pattern: /^Tilbakemelding fra NAV: (.+)$/,
    replace: 'Feedback from NAV: $1',
  },
  {
    pattern: /^NAV avviste inntektsmeldingen \(([^)]+)\)\. Kontroller opplysningene og send på nytt\.$/,
    replace: 'NAV rejected the income report ($1). Review the details and submit again.',
  },
  {
    pattern: /^Hentet (\d+) sykmeldinger fra NAV \((\d+) nye, (\d+) oppdatert\)\.$/,
    replace: 'Fetched $1 sick notes from NAV ($2 new, $3 updated).',
  },
  {
    pattern: /^Hentet (\d+) forespørsler fra NAV \((\d+) nye, (\d+) oppdatert\)\.$/,
    replace: 'Fetched $1 requests from NAV ($2 new, $3 updated).',
  },

  // --- /hr/ dynamic lines ---
  {
    pattern: /^Varsel om sertifikater: (.+?)\. Se avsnittet «Kurs og sertifikater» nedenfor\.$/,
    replace: (_m, body) => {
      const translated = body
        .replace(/(\d+) utløpt\(e\) sertifikat\(er\)/g, '$1 expired certificate(s)')
        .replace(
          /(\d+) sertifikat\(er\) som utløper innen 60 dager/g,
          '$1 certificate(s) expiring within 60 days',
        )
        .replace(' og ', ' and ');
      return `Certificate alert: ${translated}. See the "Courses & certificates" section below.`;
    },
  },
  {
    pattern: /^Personalmappe for (.+)$/,
    replace: 'Personnel file for $1',
  },
  {
    pattern: /^(\d+) mnd oppsigelse(?: · prøvetid til (.+))?$/,
    replace: (_m, m, prob) =>
      `${m} mo. notice${prob ? ` · probation until ${translateDateSegment(prob)}` : ''}`,
  },
  {
    pattern: /^(.+?) \(løpende\) · (.+?) \(([\d.,]+) t\/uke\)$/,
    replace: (_m, start, place, hrs) =>
      `${translateDateSegment(start)} (permanent) · ${place} (${decDot(hrs)} h/week)`,
  },
  {
    pattern: /^(.+?) – (.+?) · (.+?) \(([\d.,]+) t\/uke\)$/,
    replace: (_m, start, end, place, hrs) =>
      `${translateDateSegment(start)} – ${translateDateSegment(end)} · ${place} (${decDot(hrs)} h/week)`,
  },
  {
    pattern:
      /^(.+?) · (Fast ansettelse|Midlertidig ansettelse|Ekstrahjelp \/ deltid|Tilkallingsvikar|Styreverv)$/,
    replace: (_m, title, ct) => `${title} · ${CONTRACT_TYPES_EN[ct] ?? ct}`,
  },
  {
    pattern: /^(.+?)\/mnd$/,
    replace: '$1/month',
  },
  {
    pattern: /^(.+?)\/time$/,
    replace: '$1/hour',
  },
  {
    pattern: /^Fullført (\d+) av (\d+) \((\d+) %\)$/,
    replace: 'Completed $1 of $2 ($3%)',
  },
  {
    pattern: /^Marker «(.+?)» som fullført$/,
    replace: 'Mark "$1" as completed',
  },
  {
    pattern: /^Utløpt for (\d+) dager siden$/,
    replace: 'Expired $1 days ago',
  },
  {
    pattern: /^Utløper om (\d+) dager$/,
    replace: 'Expires in $1 days',
  },
  {
    pattern: /^Gyldig \((\d+) dager igjen\)$/,
    replace: 'Valid ($1 days left)',
  },
  {
    pattern: /^La til (\d+) standardpunkter for (onboarding|offboarding)\.$/,
    replace: 'Added $1 standard items for $2.',
  },

  // --- /reise/ dynamic lines ---
  {
    pattern: /^(\d{4}) \(foreløpige satser\)$/,
    replace: '$1 (provisional rates)',
  },
  {
    pattern: /^Bekreftede satser for (\d{4})$/,
    replace: 'Confirmed rates for $1',
  },
  {
    pattern: /^([\d,]+) kr\/km \(under 6 000 km\/år\)$/,
    replace: (_m, r) => `NOK ${decDot(r)}/km (under 6,000 km/year)`,
  },
  {
    pattern: /^\+([\d,]+) kr\/km per tillegg$/,
    replace: (_m, r) => `+NOK ${decDot(r)}/km per supplement`,
  },
  {
    pattern: /^([\d,]+) kr\/km$/,
    replace: (_m, r) => `NOK ${decDot(r)}/km`,
  },
  {
    pattern: /^Diett: (.+)$/,
    replace: (_m, label) => `Per diem: ${DIETT_LABELS_EN[label] ?? label}`,
  },
  {
    pattern: /^Linje (\d+)$/,
    replace: 'Line $1',
  },
  {
    pattern: /^Tur (\d+)$/,
    replace: 'Trip $1',
  },
  {
    pattern: /^Trekkfritt (.+?) \+ trekkpliktig (.+?) = (.+)$/,
    replace: 'Tax-free $1 + taxable $2 = $3',
  },
  {
    pattern: /^Sum: (.+)$/,
    replace: 'Total: $1',
  },
  {
    pattern: /^Beløp i ([A-Z]{3})$/,
    replace: 'Amount in $1',
  },
  {
    pattern: /^Beløp \(([A-Z]{3})\)$/,
    replace: 'Amount ($1)',
  },
  {
    pattern: /^Oppgi et gyldig beløp over 0 i ([A-Z]{3}) på utleggslinjen\.$/,
    replace: 'Enter a valid amount greater than 0 in $1 on the expense line.',
  },
  {
    pattern: /^Rediger utkast #(\d+)$/,
    replace: 'Edit draft #$1',
  },
  {
    pattern: /^Kjørebokstatus (\d{4}) \(grense 6 000 km per bil\)$/,
    replace: 'Mileage log status $1 (6,000 km limit per vehicle)',
  },
  {
    pattern: /^Sats: ([\d,]+) kr\/km$/,
    replace: (_m, r) => `Rate: NOK ${decDot(r)}/km`,
  },
  {
    pattern: /^Ingen bokførte kjørebokturer registrert i (\d{4}) ennå\.$/,
    replace: 'No posted mileage log trips recorded in $1 yet.',
  },
  {
    pattern: /^Bil (.+)$/,
    replace: 'Vehicle $1',
  },
  {
    pattern: /^(.+? km) av 6 000 km \(([\d,]+) %\)$/,
    replace: (_m, km, pct) => `${km} of 6,000 km (${decDot(pct)}%)`,
  },
  {
    pattern:
      /^Nærmer seg grensen: (.+? km) gjenstår før bilen blir yrkesbil \(utkast: (.+? km)\)\.$/,
    replace:
      'Approaching limit: $1 remaining before the vehicle becomes a business vehicle (draft: $2).',
  },
  {
    pattern: /^Gjenstår: (.+? km) \(bokført fradrag (.+?), i utkast (.+? km)\)\.$/,
    replace: 'Remaining: $1 (posted deduction $2, in draft $3).',
  },
  {
    pattern:
      /^Advarsel: Med (.+? km) allerede bokført i år vil denne føringen nå eller passere 6 000 km\. Bokføring etter kilometersats vil bli avvist fordi bilen da blir yrkesbil\.$/,
    replace:
      'Warning: With $1 already posted this year, this entry will reach or exceed 6,000 km. Posting at the mileage rate will be rejected because the vehicle will become a business vehicle.',
  },
  {
    pattern: /^Koblet til lønnskjøring #(\d+)$/,
    replace: 'Linked to payroll run #$1',
  },
  {
    pattern: /^Lønnskjøring #(\d+)$/,
    replace: 'Payroll run #$1',
  },
  {
    pattern: /^Bilag #(\d+)$/,
    replace: 'Voucher #$1',
  },
  {
    pattern: /^Bilag (.+)$/,
    replace: 'Voucher $1',
  },
  {
    pattern: /^Importerte (\d+) bom-\/fergepasseringer \((.+?)\) til krav #(\d+)\.$/,
    replace: 'Imported $1 toll/ferry crossings ($2) to claim #$3.',
  },
  {
    pattern: /^Krav #(\d+) er godkjent\.$/,
    replace: 'Claim #$1 has been approved.',
  },
  {
    pattern: /^Krav #(\d+) er slettet\.$/,
    replace: 'Claim #$1 has been deleted.',
  },
  {
    pattern: /^Krav #(\d+) er bokført som bilag (.+)\.$/,
    replace: 'Claim #$1 has been posted as voucher $2.',
  },
  {
    pattern: /^Krav #(\d+) er reversert \(bilag (.+)\)\.$/,
    replace: 'Claim #$1 has been reversed (voucher $2).',
  },
  {
    pattern: /^Utbetaling registrert som bilag (.+)\.$/,
    replace: 'Payout recorded as voucher $1.',
  },
  {
    pattern: /^Kvittering «(.+?)» er lagt til på krav #(\d+)\.$/,
    replace: 'Receipt "$1" has been attached to claim #$2.',
  },
  {
    pattern: /^Linjer \((\d+)\)(?: og vedlegg \((\d+)\))?$/,
    replace: (_m, lines, att) => `Lines (${lines})${att ? ` and attachments (${att})` : ''}`,
  },
  {
    pattern: /^(.+?) \((.+?)\/døgn\)$/,
    replace: '$1 ($2/24 h)',
  },
  {
    pattern: /^(\d+) (natt|netter)(?: \| (.+))?$/,
    replace: (_m, n, _u, rest) =>
      `${n} ${n === '1' ? 'night' : 'nights'}${rest ? ` | ${rest}` : ''}`,
  },
  {
    pattern:
      /^(?:.+ \| )?(?:Dagsreise 6 til 12 timer|Dagsreise over 12 timer|Overnatting på hotell \(uten måltider\)|Overnatting på hybel uten kokemulighet \/ pensjonat \/ brakke|Overnatting på hybel med kokemulighet eller privat|Langtransportsjåfør \(døgn\))(?:\s*\|\s*.+)?$/,
    replace: (full) =>
      full
        .split(' | ')
        .map((part) => {
          if (Object.hasOwn(DIETT_LABELS_EN, part)) return DIETT_LABELS_EN[part];
          const days = /^(\d+) døgn$/.exec(part);
          if (days) return `${days[1]} ${days[1] === '1' ? 'day' : 'days'}`;
          const meals = /^måltidstrekk: (.+)$/.exec(part);
          if (meals) {
            const enMeals = meals[1]
              .split(', ')
              .map((m) => MEAL_EN[m.trim()] ?? m.trim())
              .join(', ');
            return `meal deduction: ${enMeals}`;
          }
          return part;
        })
        .join(' | '),
  },
  {
    pattern: /^.+ \| (?:[\d\s.,]+ km|.+? \| (?:tilhenger|skogs-\/anleggsvei)).*$/,
    replace: (full) =>
      full
        .split(' | ')
        .map((part, idx) => {
          if (idx === 0) {
            const route = /^(.+?) til (.+)$/.exec(part);
            if (route) return `${route[1]} to ${route[2]}`;
          }
          if (part === 'tilhenger') return 'trailer';
          if (part === 'skogs-/anleggsvei') return 'forest/construction road';
          return part;
        })
        .join(' | '),
  },

  // --- /timer/ dynamic lines ---
  {
    pattern: /^Standard: ([\d.,]+) kr$/,
    replace: (_m, rate) => `Default: NOK ${decDot(rate)}`,
  },
  {
    pattern: /^Beløp til kunde eks\. mva: (.+)$/,
    replace: 'Amount to customer excl. VAT: $1',
  },
  {
    pattern: /^Rediger prosjekt (.+)$/,
    replace: 'Edit project $1',
  },
  {
    pattern: /^A-konto fakturautkast #(\d+) opprettet for (.+)$/,
    replace: 'On-account invoice draft #$1 created for $2',
  },
  {
    pattern: /^Fakturautkast #(\d+) opprettet for (.+)$/,
    replace: 'Invoice draft #$1 created for $2',
  },
  {
    pattern: /^(.+?) – lønnsomhet og WIP$/,
    replace: '$1 – profitability & WIP',
  },
  {
    pattern: /^Kunde: (.+)$/,
    replace: 'Customer: $1',
  },
  {
    pattern: /^Dimensjon: (.+)$/,
    replace: 'Dimension: $1',
  },
  {
    pattern: /^(.+?) · Netto (.+?) \/ inkl\. mva (.+?) · Gjenstående kontrakt: (.+)$/,
    replace: '$1 · Net $2 / incl. VAT $3 · Remaining contract: $4',
  },
  {
    pattern:
      /^(.+?) · (\d+) timeregistrering(?:er)? \(([\d.,]+) t\)(?: · (\d+) utlegg)? · Netto (.+?) \/ inkl\. mva (.+)$/,
    replace: (_m, proj, n, hrs, exp, net, gross) =>
      `${proj} · ${n} time ${n === '1' ? 'entry' : 'entries'} (${decDot(hrs)} h)${exp ? ` · ${exp} ${exp === '1' ? 'expense' : 'expenses'}` : ''} · Net ${net} / incl. VAT ${gross}`,
  },
  {
    pattern: /^(Fastpris|Timepris) · (.+)$/,
    replace: (_m, kind, rest) => {
      const enKind = kind === 'Fastpris' ? 'Fixed price' : 'Hourly rate';
      const enRest = rest
        .split(' · ')
        .map((part) => {
          if (part.startsWith('Kunde: ')) return `Customer: ${part.slice(7)}`;
          const fp = /^Fastpris: (.+?) \(([\d.,]+) % fremdrift\)$/.exec(part);
          if (fp) return `Fixed price: ${fp[1]} (${decDot(fp[2])}% progress)`;
          if (part.startsWith('Underprosjekt av ')) return `Sub-project of ${part.slice(17)}`;
          const pct = /^([\d.,]+) %$/.exec(part);
          if (pct) return `${decDot(pct[1])}%`;
          return part;
        })
        .join(' · ');
      return `${enKind} · ${enRest}`;
    },
  },
  {
    pattern: /^Mangler felt (.+)$/,
    replace: 'Missing field $1',
  },
  {
    pattern: /^Fastpris · ([\d,]+) %$/,
    replace: (_m, pct) => `Fixed price · ${decDot(pct)}%`,
  },
  {
    pattern: /^Fastpris (.+)$/,
    replace: 'Fixed price $1',
  },
  {
    pattern: /^Utkast: (.+)$/,
    replace: 'Draft: $1',
  },
  {
    pattern: /^Total inntekt: (.+)$/,
    replace: 'Total revenue: $1',
  },
  {
    pattern: /^([\d.,]+) t totalt$/,
    replace: (_m, h) => `${decDot(h)} h total`,
  },
  {
    pattern: /^Utlegg (.+?) · Hovedbok (.+)$/,
    replace: 'Expenses $1 · General ledger $2',
  },
  {
    pattern: /^Dekningsgrad: (.+)$/,
    replace: 'Gross margin: $1',
  },
  {
    pattern: /^Budsjett: (.+)$/,
    replace: 'Budget: $1',
  },
  {
    pattern: /^Kontrakt: (.+)$/,
    replace: 'Contract: $1',
  },
  {
    pattern: /^Faktura (.+)$/,
    replace: 'Invoice $1',
  },
  {
    pattern: /^Utkast #(\d+)$/,
    replace: 'Draft #$1',
  },
  {
    pattern: /^(.+?) \(under (.+?)\)$/,
    replace: '$1 (under $2)',
  },
  {
    pattern: /^([\d.,]+) t av ([\d.,]+) t$/,
    replace: (_m, h1, h2) => `${decDot(h1)} h of ${decDot(h2)} h`,
  },
  {
    pattern: /^([\d,]+) % \(over budsjett\)$/,
    replace: (_m, pct) => `${decDot(pct)}% (over budget)`,
  },
  {
    pattern: /^Gruppering for faktura til (.+)$/,
    replace: 'Invoice grouping for $1',
  },
  {
    pattern: /^Fakturert \(#(\d+)\)$/,
    replace: 'Invoiced (#$1)',
  },
  {
    pattern: /^Lagret ([\d.,]+) t på (.+?) \((.+?)\)\.$/,
    replace: (_m, h, code, amt) => `Saved ${decDot(h)} h on ${code} (${amt}).`,
  },
  {
    pattern: /^Oppdaterte prosjekt (.+?) \((.+?)\)\.$/,
    replace: 'Updated project $1 ($2).',
  },
  {
    pattern: /^Opprettet prosjekt (.+?) \((.+?)\)\.$/,
    replace: 'Created project $1 ($2).',
  },
  {
    pattern: /^La til utlegg «(.+?)» \((.+?) til kunde\)\.$/,
    replace: 'Added expense "$1" ($2 to customer).',
  },
  {
    pattern: /^(.+?)\/t$/,
    replace: '$1/h',
  },

  // --- /vaktplan/ dynamic lines ---
  {
    pattern: /^Beregnet arbeidstid: ([\d,]+) timer$/,
    replace: (_m, h) => `Calculated working hours: ${decDot(h)} hours`,
  },
  {
    pattern: /^Ukentlig vaktplan – Uke (\d+) \((\d{4})\)$/,
    replace: 'Weekly shift schedule – Week $1 ($2)',
  },
  {
    pattern: /^(.+?) til (.+?) · (\d+) aktive vakter$/,
    replace: (_m, d1, d2, n) =>
      `${translateDateSegment(d1)} to ${translateDateSegment(d2)} · ${n} active shifts`,
  },
  {
    pattern: /^(Man|Tir|Ons|Tor|Fre|Lør|Søn) (\d{1,2})\. (jan|feb|mar|apr|mai|jun|jul|aug|sep|okt|nov|des)$/,
    replace: (_m, wd, day, mon) =>
      `${NB_WEEKDAY_SHORT[wd] ?? wd} ${day} ${NB_MONTH_SHORT[mon] ?? mon}`,
  },
  {
    pattern: /^([\d,]+) t · (.+)$/,
    replace: (_m, h, cost) => `${decDot(h)} h · ${cost}`,
  },
  {
    pattern: /^(\d{2}:\d{2}-\d{2}:\d{2}) \(([\d,]+) t\)$/,
    replace: (_m, span, h) => `${span} (${decDot(h)} h)`,
  },
  {
    pattern: /^Uke (\d*) \((.+?)\)$/,
    replace: (_m, wk, d) => `Week ${wk} (${translateDateSegment(d)})`,
  },
  {
    pattern: /^([\d,]+) t\/uke · Snitt ([\d,]+) %$/,
    replace: (_m, h, avg) => `${decDot(h)} h/week · Avg ${decDot(avg)}%`,
  },
  {
    pattern: /^([\d,]+) \/ ([\d,]+) t$/,
    replace: (_m, a, c) => `${decDot(a)} / ${decDot(c)} h`,
  },
  {
    pattern: /^Overbooket \(([\d,]+) %\)$/,
    replace: (_m, pct) => `Overbooked (${decDot(pct)}%)`,
  },
  {
    pattern: /^Fjern allokering (.+)$/,
    replace: 'Remove allocation $1',
  },
  {
    pattern: /^Feriepengeavsetningen stemmer allerede med valgt sats for (\d{4})\.$/,
    replace: 'Holiday pay accrual already matches the selected rate for $1.',
  },
  {
    pattern: /^Begrunnelse for reversering av bilag (.+)$/,
    replace: 'Reason for reversing voucher $1',
  },
  {
    pattern:
      /^Feriepengejustering er bokført som bilag (.+?) \((.+?) feriepenger, (.+?) AGA\)\.$/,
    replace: 'Holiday pay adjustment posted as voucher $1 ($2 holiday pay, $3 AGA).',
  },
  {
    pattern: /^Feriepengejusteringen er reversert med bilag (.+)\.$/,
    replace: 'The holiday pay adjustment has been reversed with voucher $1.',
  },
  {
    pattern: /^Ingen bokførte lønnskjøringer med feriepengegrunnlag funnet for (\d{4})\.$/,
    replace: 'No posted payroll runs with a holiday pay basis were found for $1.',
  },
  {
    pattern: /^Regnskapsåret (\d{4}) er avsluttet og kan ikke bokføres i\.$/,
    replace: 'Financial year $1 is closed and cannot be posted to.',
  },
  {
    pattern: /^Perioden (\d{4}-\d{2}) er låst\. Velg en åpen bokføringsdato i (\d{4})\.$/,
    replace: 'Period $1 is locked. Choose an open posting date in $2.',
  },
  {
    pattern:
      /^Selskapet er oppløst per ([^,]+), og det kan ikke bokføres etter dette\.$/,
    replace: 'The company was wound up on $1 and cannot be posted to after this date.',
  },
  {
    pattern:
      /^(.+) har allerede fått utbetalt ([\d.]+) kr i feriepenger for (\d{4}) i (\d{4}), som er mer enn ny avsetning \(([\d.]+) kr\)\.$/,
    replace:
      '$1 has already been paid NOK $2 in holiday pay for $3 in $4, which exceeds the new accrual (NOK $5).',
  },
  {
    pattern: /^Etterberegning feriepenger (\d{4})$/,
    replace: 'Holiday pay recalculation $1',
  },
  {
    pattern: /^Etterberegning skyldige feriepenger (\d{4})$/,
    replace: 'Holiday pay liability recalculation $1',
  },
  {
    pattern: /^Nedjustering skyldige feriepenger (\d{4})$/,
    replace: 'Holiday pay liability reduction $1',
  },
  {
    pattern: /^Nedjustering feriepenger (\d{4})$/,
    replace: 'Holiday pay reduction $1',
  },
  {
    pattern: /^Etterberegning AGA av feriepenger (\d{4})$/,
    replace: 'AGA on holiday pay recalculation $1',
  },
  {
    pattern: /^Etterberegning påløpt AGA på feriepenger (\d{4})$/,
    replace: 'Accrued AGA on holiday pay recalculation $1',
  },
  {
    pattern: /^Nedjustering påløpt AGA på feriepenger (\d{4})$/,
    replace: 'Accrued AGA on holiday pay reduction $1',
  },
  {
    pattern: /^Nedjustering AGA av feriepenger (\d{4})$/,
    replace: 'AGA on holiday pay reduction $1',
  },
  {
    pattern: /^Omfordeling skyldige feriepenger (\d{4})$/,
    replace: 'Holiday pay liability reallocation $1',
  },
  {
    pattern: /^Omfordeling påløpt AGA på feriepenger (\d{4})$/,
    replace: 'Accrued AGA on holiday pay reallocation $1',
  },
  {
    pattern: /^Publiserte (\d+) vakter for uken\.$/,
    replace: 'Published $1 shifts for the week.',
  },
  {
    pattern: /^(\d+) t (\d{2}) min$/,
    replace: '$1 h $2 min',
  },
  {
    pattern:
      /^Send a-melding for (januar|februar|mars|april|mai|juni|juli|august|september|oktober|november|desember) (\d{4})$/i,
    replace: (_m, mon: string, yr: string) =>
      `Submit a-melding for ${NB_MONTH_NAMES[mon.toLowerCase()] ?? mon} ${yr}`,
  },
  {
    pattern: /^([^:]+): (\d+(?:,\d+)?) t$/,
    replace: (_m, code: string, hrs: string) => `${code}: ${hrs.replace(',', '.')} h`,
  },
];

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
