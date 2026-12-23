import type { TranslationBundle } from '../../types';

/**
 * English translations for the interactive product showcase («Se Myntos i bruk.»)
 * on the public homepage (`/`).
 */
const exact: Record<string, string> = {
  // --- Section header, tabs, browser chrome, controls ---
  'Se Myntos i bruk.': 'See Myntos in action.',
  'Rolig forhåndsvisning rett fra appen.': 'Calm preview straight from the app.',
  'Velg arbeidsflyt i Myntos': 'Choose a workflow in Myntos',
  Kvitteringer: 'Receipts',
  'MVA-melding': 'VAT return',
  App: 'App',
  'La KI gjøre hele regnskapet for deg. Bare skriv hva du trenger hjelp til.':
    'Let AI handle your entire books for you. Just write what you need help with.',
  'Eksempelvindu fra Myntos': 'Myntos preview window',
  'Spill av denne visningen på nytt': 'Replay this preview',
  'Spill på nytt': 'Replay',
  'Lukk forhåndsvisning': 'Close preview',
  'Forhåndsvisning av fakturautkast som PDF': 'Preview of invoice draft as PDF',
  'Velg en fane over for å se en annen del av Myntos.':
    'Pick a tab above to see another part of Myntos.',
  'Auto-demo på': 'Auto-demo on',

  // --- Scene 1: KI ---
  'Myntos KI': 'Myntos AI',
  'Jeg har lest hele regnskapet ditt. Spør meg om hva som helst.':
    'I have read your entire books. Ask me anything.',
  'KI kan utføre oppgavene i regnskapet for deg og svare på alt fra tallene dine.':
    'AI can carry out accounting tasks for you and answer any question from your numbers.',
  'Send faktura til Bryggen Kjøkkenstudio AS for 18 timer snekkerarbeid à 750 kr':
    'Send an invoice to Bryggen Kjøkkenstudio AS for 18 hours of carpentry at NOK 750',
  'Slår opp Bryggen Kjøkkenstudio AS i Enhetsregisteret …':
    'Looking up Bryggen Kjøkkenstudio AS in Enhetsregisteret …',
  'Fylt ut med KI': 'Filled in by AI',
  'Org.nr 928 410 212 · Forfall 25.10.2026': 'Org. no. 928 410 212 · Due 25.10.2026',
  'Timearbeid snekker': 'Carpentry hours',
  '18 tim × 750,00 kr · 25 % mva': '18 hrs × NOK 750.00 · 25% VAT',
  'Sendes med': 'Sent via',
  'Alle detaljer': 'All details',
  Forhåndsvis: 'Preview',
  'Utsted og send som EHF': 'Issue and send as EHF',
  'Utsted uten å sende': 'Issue without sending',
  'Last ned PDF-utkast': 'Download PDF draft',
  'Forkast utkast': 'Discard draft',
  '✓ Sendt via EHF': '✓ Sent via EHF',
  'Faktura #1042 · Bryggen Kjøkkenstudio AS': 'Invoice #1042 · Bryggen Kjøkkenstudio AS',
  'Bokført som bilag #216 · KID 104284': 'Booked as voucher #216 · KID 104284',
  'Hvor mye har vi brukt på materialer i år, og hva skylder vi i mva nå?':
    'How much have we spent on materials this year, and what do we owe in VAT now?',
  'Leser hovedbok og mva-kontoer for 2026 …':
    'Reading general ledger and VAT accounts for 2026 …',
  'Hittil i 2026 har Snekker Solberg AS bokført':
    'So far in 2026, Snekker Solberg AS has booked',
  'på materialer (19 bilag). Med faktura #1042 ligger 5. termin an til':
    'on materials (19 vouchers). Including invoice #1042, term 5 stands at',
  'å betale i mva (frist 10. desember).': 'to pay in VAT (due 10 December).',
  '4000 Råvarer og materialer (19 bilag)': '4000 Raw materials and supplies (19 vouchers)',
  'Utgående / inngående mva (5. termin inkl. #1042)':
    'Output / input VAT (term 5 incl. #1042)',
  'Foreløpig mva å betale (5. termin)': 'Estimated VAT due (term 5)',
  'Alt er klart for 5. termin mva-melding.':
    'Everything is ready for the term 5 VAT return.',
  'Vil du levere den nå?': 'Would you like to file it now?',
  'Lever mva-melding →': 'File VAT return →',
  'Spør om fakturaer, bilag, mva eller frister …':
    'Ask about invoices, vouchers, VAT, or deadlines …',
  'Melding til Myntos KI': 'Message to Myntos AI',
  'Legg ved fil': 'Attach file',
  'KI-nivå': 'AI level',

  // --- Scene 4: Faktura ---
  'Lim inn kundens e-post eller beskriv salget med egne ord.':
    "Paste the customer's email or describe the sale in your own words.",
  'EHF aktivert': 'EHF enabled',
  'Fyll ut med KI': 'Fill in with AI',
  'Faktura til Bygg AS for 10 timer rådgivning levert 14. oktober, 1 500 kroner timen. Deres ref: Ola Nordmann':
    'Invoice Bygg AS for 10 hours of advisory delivered 14 October, NOK 1,500 per hour. Their ref: Ola Nordmann',
  'Beskriv salget for KI': 'Describe the sale for AI',
  'Fyll ut fakturaen': 'Fill in the invoice',
  'Slår opp Fjordhytta AS i Enhetsregisteret og kontrollerer fakturaregler …':
    'Looking up Fjordhytta AS in Enhetsregisteret and checking invoice rules …',
  'Alt som fylles inn av KI, merkes tydelig før utstedelse.':
    'Everything filled in by AI is clearly marked before issuing.',
  'Fyll inn manuelt': 'Fill in manually',
  'Org.nr 924 815 630 · Forfall 28.10.2026': 'Org. no. 924 815 630 · Due 28.10.2026',
  'Montering av kjøkken': 'Kitchen installation',
  '14 tim × 850,00 kr · 25 % mva': '14 hrs × NOK 850.00 · 25% VAT',
  'Eikelister og beslag': 'Oak mouldings and fittings',
  '1 stk × 3 200,00 kr · 25 % mva': '1 pc × NOK 3,200.00 · 25% VAT',
  'Deres ref.': 'Their ref.',

  // --- Scene 2: Kvitteringer ---
  'Registrer betaling': 'Record payment',
  'Last opp bilag': 'Upload receipt',
  'Skriv hva som skjedde': 'Describe what happened',
  'Slipp kvittering eller faktura her': 'Drop a receipt or invoice here',
  'PDF, bilde eller skjermbilde. Myntos leser bilaget og foreslår føring.':
    'PDF, image, or screenshot. Myntos reads the receipt and suggests the booking.',
  Klar: 'Ready',
  'Leser kvittering og foreslår konto og mva …':
    'Reading receipt and suggesting account and VAT …',
  '14.10.2026 · Utbetaling (kjøp)': '14.10.2026 · Payment out (purchase)',
  '4000 Råvarer og materialer': '4000 Raw materials and supplies',
  'Mva-kode': 'VAT code',
  '1: 25 % – Inngående (490,00 kr)': '1: 25% – Input VAT (NOK 490.00)',
  'Betalt fra': 'Paid from',
  '1920 Driftskonto': '1920 Operating bank account',
  'Bekreft og bokfør': 'Confirm and book',
  'Bokført som bilag #215': 'Booked as voucher #215',
  'Maxbo Proff AS · 2 450,00 kr på 4000 Råvarer og materialer. Vedlegg arkivert i 5 år.':
    'Maxbo Proff AS · NOK 2,450.00 on 4000 Raw materials and supplies. Attachment archived for 5 years.',

  // --- Scene 3: MVA-melding ---
  '5. termin 2026 (september–oktober)': 'Term 5, 2026 (September–October)',
  'Frist 10. desember 2026 · RF-0002': 'Due 10 December 2026 · RF-0002',
  Grunnlag: 'Basis',
  Sats: 'Rate',
  'Utgående merverdiavgift, høy sats': 'Output VAT, standard rate',
  'Fradragsberettiget inngående mva, høy sats': 'Deductible input VAT, standard rate',
  'Utgående mva': 'Output VAT',
  'Inngående mva': 'Input VAT',
  'Å betale': 'Amount due',
  'Avstemming mot hovedboken': 'General ledger reconciliation',
  'Ingen avvik funnet': 'No discrepancies found',
  'Mva-kontoene stemmer på øret mot bokførte bilag for terminen.':
    'VAT accounts match posted vouchers for the term to the exact øre.',
  'Kontroller og send mva-meldingen': 'Validate and file VAT return',
  'Innlevering til Skatteetaten via Altinn': 'Filing to Skatteetaten via Altinn',

  // --- Scene 5: Skattemelding ---
  'Skattemelding og næringsspesifikasjon 2026': 'Tax return and business specification 2026',
  'Aksjeselskap (AS) · Frist 31. mai 2027': 'Limited company (AS) · Due 31 May 2027',
  'Kontrollerer …': 'Validating …',
  Driftsinntekter: 'Operating revenue',
  Driftskostnader: 'Operating expenses',
  'Permanente forskjeller': 'Permanent differences',
  'Skattepliktig alminnelig inntekt': 'Taxable ordinary income',
  'Kontroll hos Skatteetaten': 'Validation with Skatteetaten',
  'Altinn-systembruker': 'Altinn system user',
  'Kontrollerer skattemeldingen automatisk hos Skatteetaten …':
    'Validating the tax return automatically with Skatteetaten …',
  'Send inn skattemeldingen': 'Submit tax return',
  'Du ser alltid beregnet skatt fra Skatteetaten før du sender':
    'You always see calculated tax from Skatteetaten before submitting',

  // --- Scene 6: Lønn ---
  'Lønnskjøring for oktober 2026': 'Payroll run for October 2026',
  'Utbetaling 25.10.2026 · Skattekort hentet fra Skatteetaten':
    'Payout 25.10.2026 · Tax cards fetched from Skatteetaten',
  'A-melding klar': 'A-melding ready',
  Fastlønn: 'Base salary',
  'Bonus / tillegg': 'Bonus / allowance',
  Skattetrekk: 'Tax withholding',
  'Bonus for Ingrid Solberg': 'Bonus for Ingrid Solberg',
  'Bonus for Jonas Bakke': 'Bonus for Jonas Bakke',
  Bruttolønn: 'Gross salary',
  'Arbeidsgiveravgift (14,1 %)': "Employer's NIC (14.1%)",
  'Netto til utbetaling': 'Net payout',
  'Bokfør lønnskjøring': 'Book payroll run',
  'Bokføres i LONN med lønnsslipper og A-melding':
    'Booked in LONN with payslips and A-melding',

  // --- Scene 7: App ---
  'Forhåndsvisning av Myntos-appen på mobil': 'Preview of the Myntos mobile app',
  Snarveier: 'Shortcuts',
  'Før timer': 'Log hours',
  'Ny kjøretur': 'New trip',
  'Kommende frister': 'Upcoming deadlines',
  '5. termin MVA': 'Term 5 VAT',
  'Frist 10. des': 'Due 10 Dec',
  'A-melding oktober': 'A-melding October',
  'Frist 5. nov': 'Due 5 Nov',
  Kommende: 'Upcoming',
  'Ubetalte fakturaer': 'Unpaid invoices',
  '2 utestående': '2 outstanding',
  'Skann eller velg bilag': 'Scan or pick a receipt',
  'Skann en eller flere sider. Kantgjenkjenning og beskjæring skjer lokalt på telefonen.':
    'Scan one or more pages. Edge detection and cropping happen locally on your phone.',
  'Skann dokument': 'Scan document',
  Kamera: 'Camera',
  Bilder: 'Photos',
  'PDF / fil': 'PDF / file',
  'KI-bilag': 'AI voucher',
  'Beskriv hva betalingen gjaldt for KI …': 'Describe the payment for AI …',
  'Plasser dokumentet i rammen': 'Place document inside frame',
  'Lagre (1)': 'Save (1)',
  'Skann flere sider': 'Scan more pages',
  'Side 1': 'Page 1',
  '→ Før bilag nå': '→ Book voucher now',
  'Lagre til senere': 'Save for later',
  'Bilag #215 er bokført og dokumentene er lagt i bilagsarkivet.':
    'Voucher #215 has been booked and the files are stored in the archive.',
  '1 bilag': '1 receipt',
  'Trykk for å legge til eller endre': 'Tap to add or edit',
  'Endre ⌄': 'Edit ⌄',
  'Leser bilaget med KI (Lite) …': 'Reading receipt with AI (Lite) …',
  'Før bilag manuelt': 'Enter voucher manually',
  '14. okt. 2026 · Utbetaling': '14 Oct 2026 · Payment out',
  Materialer: 'Materials',
  'Konto 4000': 'Account 4000',
  'Mva 25 % (kode 1)': 'VAT 25% (code 1)',
  Vedlegg: 'Attachment',
  '1 fil arkiveres': '1 file archived',
  'Bankkonto (1920)': 'Bank account (1920)',
  '✓ Bokfør og arkiver (1 fil)': '✓ Book and archive (1 file)',
  'Rediger manuelt': 'Edit manually',
  'Faner i mobilappen': 'Mobile app tabs',
  'Hele regnskapet med i lomma.': 'Your entire books in your pocket.',
  'Skann kvitteringer på sekunder med kamera og KI, logg timer og GPS-kjørebok, og få varsler før mva- og skattefrister.':
    'Scan receipts in seconds with camera and AI, log hours and GPS mileage, and get reminders before VAT and tax deadlines.',
  'Skann bilag rett fra kamera eller Del-menyen, også uten nett':
    'Scan receipts straight from the camera or Share menu, even offline',
  'Face ID, Touch ID og biometrisk lås på enheten':
    'Face ID, Touch ID, and biometric lock on your device',
  '0 kr inkludert for alle bedrifter i Myntos':
    'NOK 0 included for every business in Myntos',
  'Tilgjengelig på App Store og Google Play': 'Available on the App Store and Google Play',
  'Last ned fra': 'Download on the',
  'Tilgjengelig på': 'Get it on',
};

const bundle: TranslationBundle = { exact };

export default bundle;

