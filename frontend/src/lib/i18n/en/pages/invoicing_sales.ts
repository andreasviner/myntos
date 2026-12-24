/**
 * English translation bundle for invoicing, sales, purchasing, and approval pages:
 * /faktura/, /tilbud/, /massefakturering/, /vis-dokument/, /parter/, /produkter/,
 * /innkommende/, /leverandorfaktura/, /attestering/, /autopost/.
 */

import type { PatternRule, TranslationBundle } from '../../types';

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

function translateRoleLabel(role: string): string {
  switch (role.trim()) {
    case 'Eier':
      return 'Owner';
    case 'Administrator eller eier':
      return 'Administrator or owner';
    case 'Regnskapsfører / medlem':
      return 'Accountant / member';
    case 'Medlem eller høyere':
      return 'Member or higher';
    default:
      return role;
  }
}

function translateDocKind(kind: string): string {
  switch (kind.trim()) {
    case 'Faktura':
      return 'Invoice';
    case 'Kreditnota':
      return 'Credit note';
    case 'Tilbud':
      return 'Quote';
    case 'Ordrebekreftelse':
      return 'Order confirmation';
    case 'faktura':
      return 'invoice';
    case 'kreditnota':
      return 'credit note';
    case 'tilbud':
      return 'quote';
    case 'ordrebekreftelse':
      return 'order confirmation';
    case 'leverandørfaktura':
      return 'supplier invoice';
    case 'leverandørkreditnota':
      return 'supplier credit note';
    default:
      return kind;
  }
}

function translateReminderKind(kind: string): string {
  switch (kind.trim()) {
    case 'Betalingspåminnelse':
      return 'Payment reminder';
    case 'Purring':
      return 'Formal reminder';
    case 'Inkassovarsel':
      return 'Debt collection notice';
    default:
      return kind;
  }
}

function translateApprovalStatus(status: string): string {
  switch (status.trim()) {
    case 'Venter':
      return 'Pending';
    case 'Delvis godkjent':
      return 'Partially approved';
    case 'Godkjent':
      return 'Approved';
    case 'Avvist':
      return 'Rejected';
    case 'Trukket':
    case 'Trukket tilbake':
      return 'Withdrawn';
    default:
      return status;
  }
}

function translateAttesteringDocKind(kind: string): string {
  switch (kind.trim()) {
    case 'Alle dokumenter':
      return 'All documents';
    case 'Leverandørfaktura':
      return 'Supplier invoice';
    case 'Reiseregning / utlegg':
      return 'Travel / expense claim';
    default:
      return kind;
  }
}

function translateFillPart(part: string): string {
  switch (part.trim()) {
    case 'kunden':
      return 'the customer';
    case 'kjøperen':
      return 'the buyer';
    case 'leveringsdatoen':
      return 'the delivery date';
    case 'forfallsdatoen':
      return 'the due date';
    case 'leveringsstedet':
      return 'the delivery place';
    case 'referansen':
      return 'the reference';
    case 'bestillingsnummeret':
      return 'the PO number';
    case 'friteksten':
      return 'the free text';
    case 'en linje':
      return 'one line';
    default:
      return part.replace(/^(\d+) linjer$/, '$1 lines');
  }
}

function translateDocDiscount(raw: string): string {
  const pct = /^(.+?) % fakturarabatt$/.exec(raw.trim());
  if (pct) return `${pct[1].replace(',', '.')}% invoice discount`;
  const amt = /^(.+?) kr fakturarabatt \(eks\. mva\)$/.exec(raw.trim());
  if (amt) {
    const enAmt = amt[1].replace(',', '.').replace(/[\s\u00a0]+/g, ',');
    return `NOK ${enAmt} invoice discount (excl. VAT)`;
  }
  return raw;
}

function translateDoneFiles(text: string): string {
  switch (text.trim()) {
    case 'PDF-en er lagret sammen med bilaget.':
      return 'The PDF has been saved with the voucher.';
    case 'PDF-en og EHF-filen er lagret sammen med bilaget.':
      return 'The PDF and EHF file have been saved with the voucher.';
    case 'EHF-filen er laget, men ikke sendt. Send den med «Send som EHF» når du er klar.':
      return 'The EHF file has been created, but not sent. Send it with "Send as EHF" when ready.';
    case 'Kunden kan ikke ta imot e-faktura (EHF), så last ned PDF-en og send den selv.':
      return 'The customer cannot receive e-invoices (EHF), so download the PDF and send it yourself.';
    case 'EHF-filen er laget, men kunden har ikke organisasjonsnummer, så send PDF-en selv.':
      return 'The EHF file has been created, but the customer has no organisation number, so send the PDF yourself.';
    case 'EHF-filen er laget og lagret sammen med PDF-en. Filene sendes for hånd.':
      return 'The EHF file has been created and saved with the PDF. The files must be sent manually.';
    default:
      return text;
  }
}

function translateSendingSentence(text: string): string {
  const trimmed = text.trim();
  if (trimmed === 'EHF-en er levert til kundens system.') {
    return "The EHF has been delivered to the customer's system.";
  }
  if (trimmed === 'EHF-en er sendt. Vi venter på kvittering fra kundens system.') {
    return "The EHF has been sent. Waiting for receipt from the customer's system.";
  }
  const fail =
    /^EHF-en kom ikke fram til kunden\.(?: Tilgangspunktet sa: «(.+)»\.)? Du kan sende den på nytt, eller sende PDF-en selv\.$/.exec(
      trimmed,
    );
  if (fail) {
    return fail[1]
      ? `The EHF did not reach the customer. The access point replied: "${fail[1]}". You can resend it, or send the PDF yourself.`
      : 'The EHF did not reach the customer. You can resend it, or send the PDF yourself.';
  }
  return text;
}

function translateDateSegment(text: string): string {
  return text.replace(
    /\b(\d{1,2})\.\s+(jan\.|feb\.|mar\.|apr\.|mai|jun\.|jul\.|aug\.|sep\.|okt\.|nov\.|des\.)\s+(\d{4})\b/gi,
    (_m, d, mon, y) => `${d} ${NB_MONTHS_SHORT[mon.toLowerCase()] ?? mon} ${y}`,
  );
}

const EXACT: Record<string, string> = {
  // =========================================================================
  // /attestering/: Purchase approvals & approval workflow
  // =========================================================================
  Internkontroll: 'Internal control',
  'Attestering for': 'Approvals for',
  'Send til attestering': 'Submit for approval',
  'Godkjenn leverandørfakturaer og reiseregninger før utbetaling, og sett opp regler med beløpsgrenser og to-trinns kontroll.':
    'Approve supplier invoices and travel expense claims before payout, and configure rules with amount thresholds and two-step control.',
  'Henter attesteringer …': 'Loading approvals …',
  'Visning for attestering': 'Approval view',
  Attesteringskø: 'Approval queue',
  Attesteringsregler: 'Approval rules',
  'Send dokument til attestering': 'Submit document for approval',
  'Velg en ubetalt leverandørfaktura eller en reiseregning. Myntos finner automatisk gjeldende attesteringsregel ut fra prioritet, beløp, leverandør og avdeling.':
    'Select an unpaid supplier invoice or travel expense claim. Myntos automatically matches the applicable approval rule based on priority, amount, supplier, and department.',
  Dokumenttype: 'Document type',
  'Reiseregning / utlegg': 'Travel expense / reimbursement',
  'Merknad til godkjenner (valgfritt)': 'Note for approver (optional)',
  'For eksempel kontraktsreferanse eller kort forklaring':
    'For example, a contract reference or brief explanation',
  '0 klare for deg': '0 ready for you',
  'Delvis godkjent': 'Partially approved',
  'Venter på trinn 2': 'Awaiting step 2',
  'Ferdig attestert': 'Fully approved',
  Avvist: 'Rejected',
  'Sendt tilbake': 'Returned',
  'Rollen din lar deg se attesteringskøen og historikken, men ikke sende, godkjenne eller avvise dokumenter.':
    'Your role lets you view the approval queue and history, but not submit, approve, or reject documents.',
  'Kun mine': 'Mine only',
  'Ingen attesteringsforespørsler å vise i denne visningen.':
    'No approval requests to show in this view.',
  'Ny attesteringsregel': 'New approval rule',
  'Regler vurderes i rekkefølge etter prioritet (lavest tall først). Første aktive regel som treffer dokumentet bestemmer kravet til godkjenning.':
    'Rules are evaluated in priority order (lowest number first). The first active rule matching the document determines the approval requirement.',
  Regelnavn: 'Rule name',
  'For eksempel Store leverandørfakturaer over 50 000 kr':
    'For example, Large supplier invoices over 50,000 NOK',
  'Prioritet (lavest først)': 'Priority (lowest first)',
  'Alle dokumenter': 'All documents',
  'Minstebeløp i NOK (valgfritt)': 'Minimum amount in NOK (optional)',
  'Maksbeløp i NOK (valgfritt)': 'Maximum amount in NOK (optional)',
  'Ingen øvre grense': 'No upper limit',
  'Leverandør (valgfritt)': 'Supplier (optional)',
  'Avdeling / prosjekt (valgfritt)': 'Department / project (optional)',
  'Påkrevd rolle': 'Required role',
  'Administrator eller eier': 'Administrator or owner',
  'Regnskapsfører / medlem': 'Accountant / member',
  'Medlem eller høyere': 'Member or higher',
  'Bestemt godkjenner (valgfritt)': 'Specific approver (optional)',
  'Krev to-trinns godkjenning (to ulike personer)':
    'Require two-step approval (two different people)',
  'Blokker betaling før godkjenning': 'Block payment until approved',
  'Regelen er aktiv': 'Rule is active',
  'Lagre regel': 'Save rule',
  'Gjeldende attesteringsregler': 'Current approval rules',
  'Ingen attesteringsregler er satt opp ennå. Uten regler kan alle leverandørfakturaer betales som normalt, og dokumenter kan fortsatt sendes til enkel godkjenning.':
    'No approval rules have been set up yet. Without rules, all supplier invoices can be paid as normal, and documents can still be submitted for single-step approval.',

  // =========================================================================
  // /autopost/: Automatic posting & supplier/EHF line rules
  // =========================================================================
  'Innboks og automatisering': 'Inbox and automation',
  'Styr valgfri automatisk bokføring av mottatte EHF- og e-postfakturaer. Med leverandør- og EHF-linjeregler kan ulike varelinjer på samme EHF-faktura konteres på ulike kontoer, mva-koder og avdelinger. Fakturaer som feiler sikkerhetskontrollene holdes alltid tilbake i Innboks med tydelig norsk forklaring.':
    'Manage optional automatic posting of received EHF and email invoices. With supplier and EHF line rules, different line items on the same EHF invoice can be coded to different accounts, VAT codes, and departments. Invoices that fail safety checks are always held back in Inbox with a clear explanation.',
  'Henter regler og forhåndsvisning …': 'Loading rules and preview …',
  'Automatisk bokføring og sikkerhetsgrenser': 'Automatic posting and safety limits',
  'Av (standard)': 'Off (default)',
  'Automatisk bokføring er': 'Automatic posting is',
  'slått av som standard': 'off by default',
  'for alle selskaper. Når du velger å slå den på, bokfører Myntos bare mottatte fakturaer som består alle faste kontroller: sikkerhetsgrad, maksbeløp, åpen periode, duplikatkontroll og sjekk av leverandørens mva-registrering i Brønnøysundregistrene. Hvis du tillater KI-reserve og selskapets KI er på, kjører Løynd i Norge/EØS og lagrer ingen data.':
    'for all companies. When you choose to enable it, Myntos only posts received invoices that pass all fixed checks: confidence threshold, maximum amount, open accounting period, duplicate check, and verification of the supplier\'s VAT registration in Brønnøysundregistrene. If you allow AI fallback and the company\'s AI is enabled, Løynd runs in Norway/EEA and stores no data.',
  'Bare en administrator eller eier kan slå på automatisk bokføring eller endre sikkerhetsgrensene. Du kan likevel se innstillinger, forhåndsvise mottatte fakturaer og administrere regler etter tilgangen din.':
    'Only an administrator or owner can enable automatic posting or change the safety limits. You can still view settings, preview received invoices, and manage rules according to your access level.',
  'KI er slått av for dette selskapet under': 'AI is turned off for this company under',
  '. Automatisk bokføring bruker derfor bare deterministiske leverandør- og linjeregler.':
    '. Automatic posting therefore uses only deterministic supplier and line rules.',
  'Slå på automatisk bokføring av mottatte fakturaer':
    'Enable automatic posting of received invoices',
  'Når bryteren er av, er «Kjør nå» sperret, mens forhåndsvisning alltid fungerer.':
    'When the toggle is off, "Run now" is disabled, while preview always works.',
  'Minste sikkerhetsgrad (%)': 'Minimum confidence (%)',
  'Standard 92 %. Orgnr-regler gir 97–99 % sikkerhet.':
    'Default 92%. Org. no. rules give 97–99% confidence.',
  'Maksbeløp per faktura (NOK, inkl. mva)': 'Maximum amount per invoice (NOK, incl. VAT)',
  'Fakturaer over denne grensen holdes alltid tilbake.':
    'Invoices above this limit are always held back.',
  'Krev leverandørregel': 'Require supplier rule',
  ': bare fakturaer som treffer en aktiv regel bokføres automatisk (ingen KI-reserve).':
    ': only invoices matching an active rule are posted automatically (no AI fallback).',
  'Kontroller mva-registrering i Brønnøysundregistrene':
    'Check VAT registration in Brønnøysundregistrene',
  ': hold tilbake fakturaer med fradrag for inngående mva dersom leverandøren ikke er registrert i Merverdiavgiftsregisteret (mval. § 8-1).':
    ': hold back invoices claiming input VAT deduction if the supplier is not registered in the VAT Register (VAT Act § 8-1).',
  'Bokfør som ubetalt leverandørfaktura (konto 2400)':
    'Post as unpaid supplier invoice (account 2400)',
  ': anbefalt standard slik at forfall, KID og flere EHF-konteringslinjer følges i Leverandørfakturaer.':
    ': recommended default so due dates, KID references, and multiple EHF coding lines are tracked in Supplier invoices.',
  'Forhåndsvis mottatte fakturaer': 'Preview received invoices',
  'Viser nøyaktig hvordan hver ubehandlet faktura i Innboks vil bli kontert, eller hvorfor den holdes tilbake for manuell gjennomgang.':
    'Shows exactly how each unprocessed invoice in Inbox will be coded, or why it is held back for manual review.',
  'Filtrer kilde i forhåndsvisning': 'Filter source in preview',
  'Alle kanaler': 'All channels',
  'Kun EHF': 'EHF only',
  'Kun e-post': 'Email only',
  'Oppdater forhåndsvisning': 'Refresh preview',
  'Kjør nå': 'Run now',
  'Klar til bokføring: 0': 'Ready to post: 0',
  'Holdes tilbake: 0': 'Held back: 0',
  '«Kjør nå» er deaktivert fordi automatisk bokføring er slått av over. Du kan likevel teste alle leverandør- og EHF-linjeregler i forhåndsvisningen nedenfor.':
    '"Run now" is disabled because automatic posting is turned off above. You can still test all supplier and EHF line rules in the preview below.',
  'Ingen ubehandlede fakturaer i Innboks akkurat nå.':
    'No unprocessed invoices in Inbox right now.',
  'Leverandør og faktura': 'Supplier and invoice',
  'Foreslått kontering (per linje)': 'Suggested coding (per line)',
  Sikkerhet: 'Confidence',
  'Vurdering / stoppgrunn': 'Assessment / hold reason',
  'Leverandør- og EHF-linjeregler': 'Supplier and EHF line rules',
  'Opprett regler per leverandør og eventuelt nøkkelord på EHF-varelinjer (f.eks. «frakt» til 6100 og «lisens» til 6810). Linjeregler med nøkkelord prioriteres før generelle leverandørregler, og lavest prioritetstall vinner først.':
    'Create rules per supplier and optionally by keyword on EHF line items (e.g. "frakt" to 6100 and "lisens" to 6810). Line rules with keywords take precedence over general supplier rules, and the lowest priority number wins first.',
  'Ny leverandør- eller linjeregel': 'New supplier or line rule',
  'Leverandør orgnr (valgfritt)': 'Supplier org. no. (optional)',
  'Leverandørnavn inneholder (valgfritt)': 'Supplier name contains (optional)',
  'F.eks. Telenor eller Elkjøp': 'E.g. Telenor or Elkjøp',
  'EHF-linje nøkkelord (valgfritt)': 'EHF line keyword (optional)',
  'F.eks. frakt, lisens eller strøm': 'E.g. freight, licence, or electricity',
  'Kostnadskonto (NS 4102)': 'Expense account (NS 4102)',
  '1 · Inngående mva 25 %': '1 · Input VAT 25%',
  '11 · Inngående mva 15 % (næringsmidler)': '11 · Input VAT 15% (foodstuffs)',
  '13 · Inngående mva 12 % (transport/overnatting)': '13 · Input VAT 12% (transport/accommodation)',
  '0 · Ingen mva / ikke fradragsberettiget': '0 · No VAT / non-deductible',
  '81 · Innførsel av varer 25 % (med fradrag)': '81 · Import of goods 25% (deductible)',
  '86 · Tjenester fra utlandet 25 % (med fradrag)': '86 · Services from abroad 25% (deductible)',
  'Ingen dimensjon': 'No dimension',
  'Maksbeløp for regelen i NOK (valgfritt)': 'Maximum amount for rule in NOK (optional)',
  'F.eks. 15000.00': 'E.g. 15000.00',
  'Legg til regel': 'Add rule',
  'Ingen leverandørregler opprettet ennå. Legg til din første regel over for å styre kontering av faste leverandører og EHF-linjer.':
    'No supplier rules created yet. Add your first rule above to control coding for recurring suppliers and EHF lines.',
  Treffkriterium: 'Match criterion',
  Kontering: 'Coding',
  Maksbeløp: 'Max amount',
  Revisjonslogg: 'Audit log',
  'Fullstendig sporbarhet for hver faktura som er bokført automatisk, holdt tilbake eller har feilet.':
    'Full audit trail for every invoice automatically posted, held back, or failed.',
  'Filtrer på beslutning': 'Filter by decision',
  'Alle beslutninger': 'All decisions',
  'Holdt tilbake': 'Held back',
  'Filtrer på kilde': 'Filter by source',
  'Søk leverandør eller begrunnelse …': 'Search supplier or reason …',
  'Søk i revisjonsloggen': 'Search audit log',
  'Ingen oppføringer i revisjonsloggen ennå.': 'No entries in the audit log yet.',
  Beslutning: 'Decision',
  'Forklaring og lenke': 'Explanation and link',

  // =========================================================================
  // /faktura/: Sales invoices, credit notes, reminders, recurring, logo
  // =========================================================================
  Salgsdokument: 'Sales document',
  Produkter: 'Products',
  'Regler for fakturering': 'Invoicing rules',
  'Om fakturakrav, nummerering og kreditnota':
    'About invoice requirements, numbering, and credit notes',
  'Fakturaer og kreditnotaer sendes som e-faktura (EHF) eller PDF og kontrolleres mot kravene i bokføringsforskriften § 5-1.':
    'Invoices and credit notes are sent as e-invoices (Peppol EHF) or PDF and validated against Norwegian Bookkeeping Regulation § 5-1.',
  'Fakturaen får først et nummer når den utstedes. Et utkast kan endres og slettes fritt, mens en utstedt faktura bare kan rettes med kreditnota, slik bokføringsforskriften § 5-2-7 krever.':
    'An invoice only receives a number when it is issued. A draft can be edited and deleted freely, whereas an issued invoice can only be corrected with a credit note, as required by Bookkeeping Regulation § 5-2-7.',
  'Les mer i ordboken om': 'Read more in the glossary about',
  kreditnota: 'credit notes',
  'EHF og Peppol': 'EHF and Peppol',
  'Selskapet har ikke noe kontonummer, så ingen faktura kan utstedes. Den ville sagt hva kunden skylder, men ikke hvor det skal betales.':
    'The company has no bank account number, so no invoice can be issued. It would state what the customer owes, but not where to pay.',
  'Legg det inn under Innstillinger for selskapet': 'Add it under Company settings',
  'Selskapet er ikke registrert i Merverdiavgiftsregisteret, så linjene settes til «Ikke mva-registrert» og fakturaen viser ingen merverdiavgift.':
    'The company is not registered in the VAT Register, so lines are set to "Not VAT-registered" and the invoice shows no VAT.',
  'Endre det under Innstillinger for selskapet': 'Change it under Company settings',
  'når registreringen er på plass.': 'once registration is in place.',
  'Henter fakturaer …': 'Loading invoices …',
  Fakturaseksjoner: 'Invoice sections',
  Firmalogo: 'Company logo',
  'Rollen din lar deg se fakturaene, men ikke skrive eller utstede.':
    'Your role lets you view invoices, but not create or issue them.',
  'Utstedte fakturaer og utkast': 'Issued invoices and drafts',
  Kjøper: 'Buyer',
  'Ingen fakturaer ennå.': 'No invoices yet.',
  'Skriv din første faktura': 'Write your first invoice',
  'Sett opp e-faktura (EHF) før første faktura': 'Set up e-invoicing (EHF) before your first invoice',
  'skal fakturaer til andre bedrifter sendes som e-faktura (EHF), og e-faktura er standard i Myntos. Når du utsteder en faktura til en bedrift som kan ta imot e-faktura, sendes den automatisk som EHF.':
    'invoices to other businesses must be sent as e-invoices (EHF), and e-invoicing is the default in Myntos. When you issue an invoice to a business that can receive e-invoices, it is sent automatically as EHF.',
  'Ta også imot leverandørfakturaer som e-faktura (EHF) i Myntos (kan slås av når som helst under Selskap → E-faktura)':
    'Also receive supplier invoices as e-invoices (EHF) in Myntos (can be turned off at any time under Company settings → E-invoicing)',
  'Bekreft selskapet med ID-porten, så aktiverer vi e-faktura (EHF) automatisk i samme steg.':
    'Verify the company with ID-porten and we will activate e-invoicing (EHF) automatically in the same step.',
  'En eier eller administrator må bekrefte selskapet med ID-porten og aktivere e-faktura under Organisasjon → E-faktura før selskapet kan utstede fakturaer til andre bedrifter.':
    'An owner or administrator must verify the company with ID-porten and activate e-invoicing under Company settings → E-invoicing before the company can issue invoices to other businesses.',
  'En eier eller administrator må aktivere e-faktura under Organisasjon → E-faktura før selskapet kan utstede fakturaer til andre bedrifter.':
    'An owner or administrator must activate e-invoicing under Company settings → E-invoicing before the company can issue invoices to other businesses.',
  'Slå på mottak av e-faktura (EHF)': 'Turn on receiving e-invoices (EHF)',
  'Aktiver sending og mottak av e-faktura (EHF)': 'Activate sending and receiving of e-invoices (EHF)',
  'Sending av e-faktura er allerede aktivt. Slå på mottak for å få leverandørfakturaer rett inn her under Innboks, klart for 2027.':
    'E-invoice sending is already active. Turn on receiving so supplier invoices arrive straight here in Inbox, ready for 2027.',
  'Fra 1. januar 2027 skal fakturaer til andre bedrifter sendes som e-faktura (EHF). Slå på både sending og mottak nå, så kommer leverandørfakturaer rett inn her.':
    'From 1 January 2027, invoices to other businesses must be sent as e-invoices (EHF). Turn on both sending and receiving now so supplier invoices arrive straight here.',
  'Eierskapet ble ikke bekreftet. Du kan prøve igjen når du vil aktivere e-faktura.':
    'Ownership was not verified. You can try again whenever you want to activate e-invoicing.',
  'Eierskapet ble ikke bekreftet. Du kan prøve igjen når du vil slå på mottak av e-faktura.':
    'Ownership was not verified. You can try again whenever you want to enable e-invoice receiving.',
  'Vi fikk ikke fullført oppsettet for e-faktura. Prøv igjen.':
    'Could not complete e-invoicing setup. Please try again.',
  'Fikk ikke aktivert mottak av e-faktura akkurat nå. Prøv igjen.':
    'Could not enable e-invoice receiving right now. Please try again.',
  'Fikk ikke aktivert mottak av e-faktura. Prøv igjen.':
    'Could not enable e-invoice receiving. Please try again.',
  'Oppsettet gjelder bare': 'This setup applies only to',
  sending: 'sending',
  'og endrer ikke hvor selskapet mottar leverandørfakturaer.':
    'and does not change where the company receives supplier invoices.',
  'Bekreft selskapet med ID-porten': 'Verify company with ID-porten',
  'Aktiver e-faktura (EHF)': 'Activate e-invoicing (EHF)',
  'Oppdater selskapsadresse': 'Update company address',
  'Fakturerer du bare en privatperson?': 'Only invoicing an individual?',
  'Skriv faktura uten e-faktura': 'Write invoice without e-invoicing',
  'Ny faktura': 'New invoice',
  'Lim inn kundens e-post eller beskriv salget': 'Paste the customer email or describe the sale',
  'Søk etter kunde, firmanavn eller org.nr. …': 'Search customer, company name, or org. no. …',
  'Søk etter kunde, firmanavn eller organisasjonsnummer':
    'Search customer, company name, or organisation number',
  'Skriv selv': 'Enter manually',
  'Treff i kunder og Enhetsregisteret': 'Matches in customers and Enhetsregisteret',
  'Kjøper er komplett': 'Buyer is complete',
  Bytt: 'Change',
  'Endringene gjelder bare denne fakturaen.': 'Changes apply only to this invoice.',
  'Lagre som kunde': 'Save as customer',
  'Deres referanse / kontaktperson': 'Your reference / contact person',
  'Deres referanse / kontaktperson (valgfritt)': 'Your reference / contact person (optional)',
  'F.eks. Ola Nordmann, avdeling eller prosjekt': 'E.g. Ola Nordmann, department, or project',
  'Velg lagret kontaktperson': 'Choose saved contact person',
  Datoer: 'Dates',
  'Valgfri melding, dagslogg eller spesifikasjon til kunden. Fortsetter automatisk på side 2 ved mye tekst.':
    'Optional message, work log, or specification for the customer. Automatically continues onto page 2 if long.',
  'Kundens innkjøpsordre': "Customer's purchase order",
  'Valgfritt · bakes inn i EHF': 'Optional · embedded in EHF',
  'Legg til filer': 'Add files',
  'Lim inn fakturaopplysningene fra kunden, eller beskriv salget':
    'Paste the invoice details from the customer, or describe the sale',
  'Fyll ut fakturaen': 'Fill in the invoice',
  'Legg ved timelister, kvitteringer eller spesifikasjoner (PDF, PNG, JPEG, CSV, XLSX eller ODS, maks 10 MB per fil og 15 MB samlet). Vedlegg som legges til før utstedelse, bakes inn i EHF-filen og sendes over Peppol.':
    'Attach timesheets, receipts, or specifications (PDF, PNG, JPEG, CSV, XLSX, or ODS, max 10 MB per file and 15 MB total). Attachments added before issuing are embedded in the EHF file and sent over Peppol.',
  'Legg til vedlegg': 'Add attachments',
  'Vedlegg på fakturaen': 'Invoice attachments',
  'Ingen vedlegg på denne fakturaen.': 'No attachments on this invoice.',
  'Inkludert i EHF': 'Included in EHF',
  'Inkluderes i EHF': 'Included in EHF',
  'Ikke støttet i EHF (kun portal/e-post)': 'Not supported in EHF (portal/email only)',
  'Kun portal og e-post': 'Portal and email only',
  'Lastes opp ved lagring (EHF)': 'Uploaded on save (EHF)',
  'Laster opp vedlegg …': 'Uploading attachments …',
  'Samlet størrelse på vedlegg til EHF-faktura kan være maks 15 MB.':
    'Total size of EHF invoice attachments cannot exceed 15 MB.',
  'Vedlegg merket «Inkludert i EHF» er bakt inn i den utstedte EHF-filen og kan ikke slettes. Nye vedlegg du laster opp etter utstedelse, følger kundeportalen og e-post.':
    'Attachments marked "Included in EHF" are embedded in the issued EHF file and cannot be deleted. New attachments uploaded after issue are available on the customer portal and in email.',
  'Vedlegg i PDF, PNG, JPEG, CSV, XLSX eller ODS som legges til før utstedelse, bakes inn i EHF-filen når fakturaen utstedes.':
    'Attachments in PDF, PNG, JPEG, CSV, XLSX, or ODS added before issuing are embedded in the EHF file when the invoice is issued.',
  'Legg til vedlegg for kundeportal og e-post': 'Add attachment for customer portal and email',
  'Legg til vedlegg (inkluderes i EHF ved utstedelse)':
    'Add attachment (included in EHF on issue)',
  'Vedlegget er fjernet.': 'Attachment removed.',
  'Vedlegget er lastet opp.': 'Attachment uploaded.',
  'Kunne ikke fjerne vedlegget.': 'Could not remove the attachment.',
  'Kunne ikke laste opp vedlegget.': 'Could not upload the attachment.',
  'Vedlegget ble lastet opp, men listen ble ikke oppdatert. Last inn siden på nytt.':
    'The attachment was uploaded, but the list could not be refreshed. Reload the page.',
  'Vi fyller inn det teksten sier, og bare det. Alt som fylles inn, merkes med KI.':
    'We fill in what the text states, and nothing else. Everything filled in is marked with AI.',
  'Skriv inn kjøperen selv': 'Enter the buyer manually',
  'Lagre som kunde, så står den i listen neste gang':
    'Save as customer so it appears in the list next time',
  'Kjøperen er bokføringspliktig (næringsdrivende)':
    'Buyer is subject to bookkeeping obligations (business)',
  'Levering og betaling': 'Delivery and payment',
  Leveringsdato: 'Delivery date',
  '§ 5-1-1 nr. 4': '§ 5-1-1 no. 4',
  Leveringssted: 'Place of delivery',
  'Stedet ytelsen ble levert. Også § 5-1-1 nr. 4.':
    'Where the goods or services were delivered. Also § 5-1-1 no. 4.',
  'Kreves av offentlige kjøpere.': 'Required by public-sector buyers.',
  'KID, valuta og språk': 'KID, currency, and language',
  'Betales til': 'Payable to',
  'Kontoen kunden får beskjed om å betale til. Endres under Organisasjon → Selskapet.':
    'The bank account the customer is instructed to pay to. Change under Organisation → The company.',
  'Bruk KID på fakturaen': 'Include KID payment reference on invoice',
  'Endre selv': 'Edit manually',
  'Omvendt avgiftsplikt (kjøper beregner mva)': 'Reverse charge (buyer calculates VAT)',
  'NOK (norske kroner)': 'NOK (Norwegian krone)',
  'EUR (euro)': 'EUR (euro)',
  'USD (amerikanske dollar)': 'USD (US dollar)',
  'GBP (britiske pund)': 'GBP (British pound)',
  'SEK (svenske kroner)': 'SEK (Swedish krona)',
  'DKK (danske kroner)': 'DKK (Danish krone)',
  'CHF (sveitsiske franc)': 'CHF (Swiss franc)',
  'CAD (kanadiske dollar)': 'CAD (Canadian dollar)',
  'AUD (australske dollar)': 'AUD (Australian dollar)',
  'JPY (japanske yen)': 'JPY (Japanese yen)',
  'PLN (polske zloty)': 'PLN (Polish zloty)',
  'ISK (islandske kroner)': 'ISK (Icelandic króna)',
  'Valutakurs (NOK per 1': 'Exchange rate (NOK per 1',
  'Hentes automatisk': 'Fetched automatically',
  'Hent kurs fra Norges Bank': 'Fetch rate from Norges Bank',
  Kursdato: 'Rate date',
  'La feltet stå tomt for å hente Norges Banks midkurs automatisk ved utstedelse, eller hent kurs nå for forhåndsvisning av mva i NOK (§ 5-1-1 nr. 6).':
    'Leave blank to fetch Norges Bank\'s mid-rate automatically upon issue, or fetch the rate now to preview VAT in NOK (§ 5-1-1 no. 6).',
  'Språk på faktura-PDF': 'Invoice PDF language',
  'Norske lovkrav (org.nr., MVA, Foretaksregisteret) beholdes på engelsk PDF.':
    'Norwegian statutory disclosures (org. no., MVA, Foretaksregisteret) are retained on English PDFs.',
  Fakturarabatt: 'Invoice discount',
  'Prosent (%)': 'Percentage (%)',
  'Fritekst på fakturaen': 'Free text on invoice',
  'Valgfri melding, dagslogg for måneden eller spesifikasjon til kunden. Lim gjerne inn flere linjer.':
    'Optional message, monthly daily log, or specification for the customer. Feel free to paste multiple lines.',
  'Støtter flere linjer. Hvis teksten ikke får plass på side 1, fortsetter den automatisk på side 2 av PDF-en.':
    'Supports multiple lines. If the text does not fit on page 1, it continues automatically on page 2 of the PDF.',
  'Hver linje må beskrive ytelsens art og omfang, jf. § 5-1-1 nr. 3. Pris og beløp er uten merverdiavgift.':
    'Each line must describe the nature and scope of the supply, cf. § 5-1-1 no. 3. Price and amount exclude VAT.',
  'Beskriv salget, så setter vi opp linjene': 'Describe the sale and we will set up the lines',
  'Foreslå linjer': 'Suggest lines',
  'Rabatt %': 'Discount %',
  'Legg til linje fra produktregisteret': 'Add line from product catalogue',
  'Mva i NOK (§ 5-1-1 nr. 6)': 'VAT in NOK (§ 5-1-1 no. 6)',
  'Totalt i NOK': 'Total in NOK',
  'Se over fakturaen': 'Review invoice',
  'Utsted fakturaen': 'Issue invoice',
  'Utsted uten å sende': 'Issue without sending',
  'Tilbake og endre': 'Back to edit',
  'Last ned utkastet som PDF': 'Download draft as PDF',
  'Last ned PDF-utkast': 'Download draft PDF',
  'Utkastet som PDF': 'Draft as PDF',
  'Send som EHF': 'Send as EHF',
  'Last ned EHF': 'Download EHF',
  'Se bilaget i regnskapet': 'View voucher in accounts',
  'Skriv en ny faktura': 'Write a new invoice',
  'Fakturaen som PDF': 'Invoice as PDF',
  Innbetalinger: 'Incoming payments',
  'Registrer innbetalingen når pengene har kommet, med datoen og beløpet slik kontoutskriften viser dem. Er kontoutskriften lest inn, kan du heller føre den fra linjen under':
    'Record the payment once the funds arrive, with the date and amount as shown on the bank statement. If the bank statement has been imported, you can post it directly from the line under',
  ', så blir linjen avstemt med en gang.': ', so the line is reconciled immediately.',
  'Betalt til': 'Paid to',
  'Bankkontoen (1920)': 'Bank account (1920)',
  'Kontanter (1900)': 'Cash (1900)',
  'Avregnet beløp i valuta': 'Settled amount in currency',
  'La feltet stå tomt for å avregne hele det gjenstående beløpet i fakturavaluta.':
    'Leave blank to settle the entire remaining amount in the invoice currency.',
  'Før overskytende beløp som forskudd fra kunde (konto 2900)':
    'Post excess amount as customer prepayment (account 2900)',
  'Registrer innbetalingen': 'Record payment',
  'Purring og inkassovarsel': 'Payment reminder and debt collection notice',
  'Sendte purringer og varsler': 'Sent reminders and notices',
  'Type varsel': 'Notice type',
  'Betalingspåminnelse (uten gebyr)': 'Payment reminder (no fee)',
  'Purring (med purregebyr)': 'Formal reminder (with reminder fee)',
  'Inkassovarsel (inkassoloven § 9)': 'Debt collection notice (Debt Collection Act § 9)',
  Purredato: 'Reminder date',
  'Ny forfallsdato': 'New due date',
  'Purregebyr (kr)': 'Reminder fee (NOK)',
  'Beregn forsinkelsesrente': 'Calculate late payment interest',
  'Merknad på purringen (valgfritt)': 'Note on reminder (optional)',
  'Forhåndsvisning av purring': 'Reminder preview',
  'Opprett purring og lag PDF': 'Create reminder and generate PDF',
  'Tapsfør fordring': 'Write off receivable',
  'Tapsføring bokfører gjenstående utestående beløp til konto 7830 (Tap på fordringer) og lukker kundefordringen på konto 1500. Hvis selskapet er mva-registrert og du velger å kreve tilbake mva, føres dette automatisk som «tap på krav» (mval. § 4-7) på konto 2710. Ikke før samme faktura på nytt under Mva-justeringer.':
    'Writing off posts the remaining outstanding balance to account 7830 (Bad debt losses) and closes the receivable on account 1500. If the company is VAT-registered and you choose to reclaim VAT, it is automatically posted as bad debt VAT relief (VAT Act § 4-7) on account 2710. Do not post the same invoice again under VAT adjustments.',
  Tapsføringsdato: 'Write-off date',
  'Krev tilbake mva (tap på krav, mval. § 4-7)': 'Reclaim VAT (bad debt relief, VAT Act § 4-7)',
  'For eksempel: Kunden er slått konkurs, kravet anses endelig tapt':
    'For example: Customer has gone bankrupt; claim is deemed permanently uncollectible',
  'Lagres som bilagsbegrunnelse etter bokføringsforskriften § 5-12.':
    'Saved as voucher justification under Bookkeeping Regulation § 5-12.',
  'Type kreditnota': 'Credit note type',
  'Full kreditnota (reverser hele fakturaen)': 'Full credit note (reverse entire invoice)',
  'Delkreditnota (velg linjer, antall eller beløp)':
    'Partial credit note (select lines, quantities, or amounts)',
  'Juster antall eller enhetspris på linjene som skal krediteres, eller fjern linjer som skal bli stående. Samlet kreditert beløp kan ikke overstige gjenstående krediterbart beløp.':
    'Adjust the quantity or unit price on the lines to be credited, or remove lines that should remain. The total credited amount cannot exceed the remaining creditable amount.',
  'Pris eks. mva': 'Price excl. VAT',
  'Merknad på kreditnotaen': 'Note on credit note',
  'Utsted kreditnota': 'Issue credit note',
  'Endre fakturadato': 'Change invoice date',
  'Endre dato': 'Change date',
  'Endrer fakturadato …': 'Changing invoice date …',
  'Ny fakturadato': 'New invoice date',
  'Gjeldende fakturadato': 'Current invoice date',
  'Beløp inkl. mva': 'Amount incl. VAT',
  'Betalingsstatus': 'Payment status',
  'Vanligvis dagens dato.': "Normally today's date.",
  'En utstedt faktura kan ikke endres direkte etter norsk bokføringslov. Myntos krediterer denne fakturaen automatisk i bakgrunnen og oppretter en ny faktura med nytt fakturanummer, ny KID og den nye datoen.':
    'An issued invoice cannot be edited in place under Norwegian bookkeeping law. Myntos automatically credits this invoice in the background and creates a replacement invoice with a new invoice number, a new KID, and the new date.',
  'Forfallsdato justeres automatisk etter opprinnelig betalingsfrist.':
    'Due date adjusts automatically using the original payment terms.',
  'Justert automatisk etter opprinnelig betalingsfrist.':
    'Automatically adjusted using the original payment terms.',
  'For eksempel: Rettet fakturadato': 'For example: Corrected invoice date',
  'Avansert og regnskapsdetaljer': 'Advanced and accounting details',
  'Regnskapsføring i bakgrunnen': 'Background accounting',
  'Etter bokføringsforskriften § 5-2-7 og GBS 1 reverseres den opprinnelige fakturaen med en kreditnota datert i dag, før den nye fakturaen utstedes på valgt dato.':
    "Under Norwegian bookkeeping rules (§ 5-2-7 and GBS 1), the original invoice is reversed with a credit note dated today before the replacement invoice is issued on the chosen date.",
  'Lovlig tilbakedatering innen 15 virkedager etter bokføringsforskriften § 5-1-3':
    'Lawful backdating within 15 Norwegian business days under Bookkeeping Regulations § 5-1-3',
  'Kreditnota (bakgrunn)': 'Credit note (background)',
  'Kontrollerer ny fakturadato …': 'Checking new invoice date …',
  'Kunne ikke kontrollere ny fakturadato.': 'Could not check the new invoice date.',
  'Velg en ny fakturadato.': 'Choose a new invoice date.',
  'Løs blokkerende forhold før du endrer fakturadato.':
    'Resolve blocking issues before changing the invoice date.',
  'Oppretter kreditnota og ny faktura i bakgrunnen …':
    'Creating credit note and replacement invoice in the background …',
  'Kunne ikke endre fakturadato.': 'Could not change the invoice date.',
  'Utsendelse til kunde': 'Sent to customer',
  'GBS 1 (kreditnotadato)': 'GBS 1 (credit note date)',
  'bokføringsforskriften § 5-1-3 (nummerrekkefølge)':
    'Bookkeeping Regulations § 5-1-3 (numbering sequence)',
  'merverdiavgiftsloven § 15-10': 'VAT Act § 15-10',
  'Et nytt salgsdokument skal som hovedregel dateres på utstedelsesdatoen (bokføringsforskriften § 5-1-3). Tilbakedatering er bare lov innen de første 15 virkedagene i måneden, og da til siste dato i forrige måned dersom leveringen skjedde før månedsskiftet. Ble fakturaen opprinnelig utstedt i et annet program på denne datoen, bør den i stedet bokføres med originalfakturaen som bilag under Betalinger eller Hent regnskap':
    'Under Norwegian bookkeeping law (bokføringsforskriften § 5-1-3), a new sales invoice must normally carry its actual issue date. Backdating is only permitted during the first 15 business days of a month, and only to the last day of the preceding month if delivery occurred before month-end. If this invoice was originally issued in another program on this date, book it with the original invoice PDF under Payments or Previous program instead.',
  'et nytt salgsdokument skal som hovedregel dateres på utstedelsesdatoen (bokføringsforskriften § 5-1-3). Tilbakedatering er bare lov innen de første 15 virkedagene i måneden, og da til siste dato i forrige måned dersom leveringen skjedde før månedsskiftet. Ble fakturaen opprinnelig utstedt i et annet program på denne datoen, bør den i stedet bokføres med originalfakturaen som bilag under Betalinger eller Hent regnskap':
    'Under Norwegian bookkeeping law (bokføringsforskriften § 5-1-3), a new sales invoice must normally carry its actual issue date. Backdating is only permitted during the first 15 business days of a month, and only to the last day of the preceding month if delivery occurred before month-end. If this invoice was originally issued in another program on this date, book it with the original invoice PDF under Payments or Previous program instead.',
  'Utbetaling / refusjon på kreditnota': 'Payout / refund on credit note',
  'Registrerte utbetalinger': 'Recorded payouts',
  'Registrer tilbakebetalingen til kunden med datoen og beløpet slik kontoutskriften viser dem. Utbetalingen føres som debet 1500 / kredit 1920 (eller 1900).':
    'Record the refund to the customer with the date and amount as shown on the bank statement. The payout is posted as debit 1500 / credit 1920 (or 1900).',
  'Utbetalt beløp (kr)': 'Amount paid out (NOK)',
  'Utbetalt fra': 'Paid from',
  'La feltet stå tomt for å utbetale hele gjenstående kreditnotabeløp i valuta.':
    'Leave blank to refund the entire remaining credit note amount in currency.',
  'Registrer utbetaling / refusjon': 'Record payout / refund',
  'Om e-faktura': 'About e-invoicing',
  'Faste fakturaer og abonnement': 'Recurring invoices and subscriptions',
  'Sett opp maler for månedlig, kvartalsvis, halvårlig eller årlig fakturering. Velg om Myntos skal lage utkast eller utstede og sende automatisk via EHF og e-post, og forhåndsvis både faktura-PDF og e-post før du skrur på automatikk.':
    'Set up templates for monthly, quarterly, semi-annual, or annual invoicing. Choose whether Myntos should create drafts or issue and deliver automatically via EHF and email, and preview both the invoice PDF and email before enabling automation.',
  Utsending: 'Delivery',
  Utsendingshistorikk: 'Execution history',
  'Lukk historikk': 'Close history',
  Utført: 'Executed',
  Utløst: 'Triggered',
  'Ingen utkast eller utsendelser er kjørt for denne malen ennå.':
    'No drafts or sends have been executed for this template yet.',
  'Forhåndsvisning av fast faktura': 'Recurring invoice preview',
  'Velg visning i forhåndsvisningen': 'Choose preview view',
  'E-post og utsendelse': 'Email and delivery',
  'Last ned eksempel-PDF': 'Download sample PDF',
  'Rediger mal': 'Edit template',
  'Kommende utsendelser': 'Upcoming sends',
  'Forhåndsvisningen bruker neste fakturanummer som eksempel, uten å reservere nummer eller sende noe.':
    'The preview uses the next invoice number as an example without reserving a number or sending anything.',
  'Forhåndsvisning av fast faktura som PDF': 'Recurring invoice PDF preview',
  'E-faktura (EHF over Peppol)': 'E-invoice (EHF over Peppol)',
  'E-post til kunden': 'Email to the customer',
  'Svar til': 'Reply-To',
  'Kundelenke med lesebekreftelse inkludert': 'Customer share link with read receipt included',
  'Utsending og automatisering': 'Delivery and automation',
  'Manuelt utkast': 'Manual draft',
  'Du oppretter selv utkast når du vil, og ser over før utstedelse.':
    'You generate a draft whenever you want and review it before issuing.',
  'Automatisk utkast': 'Automatic draft',
  'Myntos lager et ferdig utkast på fakturadatoen som du utsteder selv.':
    'Myntos creates a ready draft on the invoice date for you to issue yourself.',
  'Utsted og send automatisk': 'Issue and send automatically',
  'Utsteder, bokfører og sender automatisk fra kl. 07:00 på fakturadatoen.':
    'Issues, posts to the ledger, and delivers automatically from 07:00 on the invoice date.',
  Leveringsmåte: 'Delivery method',
  'Automatisk (EHF hvis kunden kan ta imot, ellers e-post)':
    'Automatic (EHF if the customer can receive it, otherwise email)',
  'Kun e-faktura (EHF over Peppol)': 'E-invoice only (EHF over Peppol)',
  'Kun e-post (PDF-vedlegg fra EØS-posttjener)': 'Email only (PDF attachment via EEA mail server)',
  'Både EHF og e-post (sende kopi på e-post)': 'Both EHF and email (send email copy)',
  'Kun utsted og bokfør (sendes ikke ut)': 'Issue and post only (do not deliver)',
  'Mottakerens e-post': 'Recipient email',
  'Fra kontaktpersoner:': 'From contacts:',
  'Tilpass e-postmelding': 'Customize email message',
  Standardmelding: 'Default message',
  'Emne på e-post': 'Email subject',
  'La stå tomt for standardemne (Faktura … fra …)':
    'Leave blank for default subject (Invoice … from …)',
  'Melding i e-posten': 'Email message',
  'Valgfri melding over fakturadetaljene. Du kan bruke plassholdere som {periode} og {forfall}.':
    'Optional message above the invoice summary. You can use placeholders like {period} and {due_date}.',
  'Sett inn plassholder:': 'Insert placeholder:',
  '{periode}': '{period}',
  '{måned}': '{month}',
  '{år}': '{year}',
  '{kvartal}': '{quarter}',
  '{forfall}': '{due_date}',
  'Inkluder sikker kundelenke for visning i nettleser (med lesebekreftelse)':
    'Include secure customer share link for viewing in the browser (with read receipt)',
  'Sett inn dynamisk periode:': 'Insert dynamic period:',
  'Valgfri melding eller fast spesifikasjon som kopieres til hver faktura. Eksempel: Gjelder {periode}.':
    'Optional note or specification copied to each invoice. Example: Covers {period}.',
  'F.eks. Ola Nordmann eller avdeling': 'E.g. Jane Doe or department',
  Prosjektreferanse: 'Project reference',
  'Valgfritt prosjekt eller avtalenummer': 'Optional project or contract number',
  'Sett inn i linjebeskrivelse:': 'Insert into line description:',
  'Se over og forhåndsvis': 'Review and preview',
  'Lagre direkte': 'Save directly',
  'Velg kunde å forhåndsvise': 'Choose customer to preview',
  'Steg i oppsett av fast faktura': 'Steps in recurring invoice setup',
  'Plan og utsending': 'Schedule and delivery',
  Fakturaoppsett: 'Invoice setup',
  'Navn på oppsettet': 'Setup name',
  'F.eks. Månedlig driftsavtale eller medlemskontingent':
    'E.g. Monthly retainer or membership fee',
  'Myntos lager ferdig utkast på fakturadatoen som du ser over og godkjenner før utstedelse.':
    'Myntos prepares a draft on the invoice date for you to review and approve before issuing.',
  'Send automatisk': 'Send automatically',
  'Utsteder, bokfører og sender fakturaen automatisk fra kl. 07:00 på fakturadatoen.':
    'Issues, posts to the ledger, and delivers the invoice automatically from 07:00 on the invoice date.',
  'Neste: Velg kunder →': 'Next: Choose customers →',
  'Legg til minst en kunde som skal få denne faste fakturaen. Du kan velge flere kunder fra kunderegisteret eller opprette nye kunder direkte her.':
    'Add at least one customer to receive this recurring invoice. You can select multiple customers from your register or add new customers manually right here.',
  'Velg kunde fra kunderegisteret': 'Select customer from register',
  'Legg til kunde': 'Add customer',
  '+ Ny kunde manuelt': '+ New customer manually',
  'Legg til ny kunde': 'Add new customer',
  'F.eks. Eksempel AS eller Ola Nordmann': 'E.g. Example Ltd or Jane Doe',
  '9 sifre for bedrift': '9 digits for business',
  'E-post for faktura': 'Invoice email',
  'Storgata 1': 'Main Street 1',
  'Lagre og legg til kunde': 'Save and add customer',
  'Valgte kunder': 'Selected customers',
  'Ingen kunder lagt til ennå. Velg en kunde over eller legg til en ny kunde manuelt.':
    'No customers added yet. Pick a customer above or add a new customer manually.',
  '← Tilbake til plan': '← Back to schedule',
  'Neste: Fakturaoppsett →': 'Next: Invoice setup →',
  '← Tilbake til kunder': '← Back to customers',
  '+ Ny fast faktura': '+ New recurring invoice',
  'Ingen faste fakturaer ennå. Opprett din første faste faktura for å komme i gang.':
    'No recurring invoices yet. Create your first recurring invoice to get started.',
  'Gi oppsettet et navn, velg intervall og hvordan fakturaene skal sendes.':
    'Give the setup a name, choose the interval, and pick how invoices should be delivered.',
  'Legg til minst en kunde som skal få denne faste fakturaen. Du kan velge fra kunderegisteret eller opprette nye kunder manuelt.':
    'Add at least one customer to receive this recurring invoice. You can pick from your customer register or create new customers manually.',
  'Fyll ut linjene og eventuelle tilpasninger, og forhåndsvis fakturaen før du lagrer.':
    'Fill in the lines and any customizations, and preview the invoice before saving.',
  'Navn, intervall og utsending': 'Name, interval, and delivery',
  'Fortsett til kunder →': 'Continue to customers →',
  'Ingen valgt ennå': 'None selected yet',
  'Fortsett til fakturaoppsett →': 'Continue to invoice setup →',
  'Linjer og tilpasninger': 'Lines and settings',
  'Sett opp med KI': 'Set up with AI',
  'Beskriv avtalen eller lim inn en e-post, så fyller KI ut alt og merker det som mangler':
    'Describe the agreement or paste an email, and AI will fill in everything and mark what is missing',
  'Beskriv den faste fakturaen eller lim inn avtaletekst':
    'Describe the recurring invoice or paste contract text',
  'F.eks. Send 5 000 kr + mva månedlig for driftsavtale til Eksempel AS, send automatisk på e-post fra 1. januar':
    'E.g. Send 5,000 NOK + VAT monthly for retainer to Example Ltd, send automatically by email from January 1',
  'Fyll ut oppsettet': 'Fill in setup',
  'KI fyller inn det du beskriver og merker felt som ikke er oppgitt, slik at du kan se over alt før du lagrer.':
    'AI fills in what you describe and marks any fields that were not stated so you can review everything before saving.',
  'Status for KI-utfylling': 'AI prefill status',
  'KI fylte ut oppsettet': 'AI filled in the setup',
  'Opprett forfalte utkast': 'Generate due drafts',
  Intervall: 'Interval',
  'Neste dato': 'Next date',
  'Ingen faste fakturaer ennå. Opprett din første mal nedenfor.':
    'No recurring invoices yet. Create your first template below.',
  'Ny fast faktura': 'New recurring invoice',
  'F.eks. Månedlig driftsavtale': 'E.g. Monthly operations agreement',
  Månedlig: 'Monthly',
  Kvartalsvis: 'Quarterly',
  Halvårlig: 'Semi-annually',
  Årlig: 'Annually',
  'Neste fakturadato': 'Next invoice date',
  Sluttdato: 'End date',
  'Betalingsfrist (dager)': 'Payment terms (days)',
  'Selskapets poststed': 'Company city',
  Fritekst: 'Free text',
  'Valgfri melding eller fast spesifikasjon som kopieres til hvert fakturautkast.':
    'Optional message or recurring specification copied to every generated invoice draft.',
  'Vises på fakturaen (støtter flere linjer; fortsetter på side 2 ved behov)':
    'Printed on the invoice (supports multiple lines; continues on page 2 if needed)',
  'Linjer i malen': 'Template lines',
  'Legg til linje fra produktregisteret i fast faktura':
    'Add line from product catalogue to recurring invoice',
  'Lagre fast faktura': 'Save recurring invoice',
  'Firmalogo på faktura-PDF og i selskapsvelgeren':
    'Company logo on invoice PDFs and in the company selector',
  Fakturanummerering: 'Invoice numbering',
  'Velg format for faktura- og kreditnotanummer. Allerede utstedte dokumenter endres ikke, og løpenummeret kan bare flyttes fremover (bokføringsforskriften § 5-1-3).':
    'Choose the format for invoice and credit note numbers. Already-issued documents are not changed, and the sequence number can only move forward (Bookkeeping Regulations § 5-1-3).',
  'Neste fakturanummer': 'Next invoice number',
  'Forventet KID i dag': 'Expected KID today',
  'KID-stil, fast eller variabel lengde og OCR-avtale styres per bankkonto.':
    'KID style, fixed or variable length, and OCR agreement are configured per bank account.',
  'Beregnes ved lagring': 'Calculated when saved',
  Nummerformat: 'Number format',
  'Årstall og løpenummer': 'Year and sequence number',
  'Starter på 0001 ved hvert årsskifte.': 'Resets to 0001 each calendar year.',
  'Nullstilles ved hvert årsskifte med årstall først.':
    'Resets each calendar year with the year first.',
  'Fortløpende nummer': 'Continuous sequence',
  'Løper videre uten å nullstilles ved årsskifte.':
    'Continues without resetting at the start of a new year.',
  'Antall sifre': 'Number of digits',
  Skilletegn: 'Separator',
  'Ingen nullutfylling (1, 2, 3 …)': 'No leading zeros (1, 2, 3 …)',
  'Neste løpenummer': 'Next sequence number',
  'Lagre fakturanummerering': 'Save invoice numbering',
  'Kunne ikke oppdatere fakturanummereringen.': 'Could not update invoice numbering.',
  'Oppgi et heltall på minst 1.': 'Enter a whole number of at least 1.',
  'Fakturanummeret er for høyt.': 'The invoice number is too high.',
  'Filtrer fakturaer etter status': 'Filter invoices by status',
  'Søk i fakturaer': 'Search invoices',
  'Søk på nr., kunde, org.nr., KID eller referanse …':
    'Search by no., customer, org. no., KID, or reference …',
  'Filtrer etter dokumenttype': 'Filter by document type',
  'Filtrer etter år': 'Filter by year',
  'Alle år': 'All years',
  'Skjul krediterte': 'Hide credited',
  'Nullstill filter': 'Reset filters',
  'Ingen fakturaer passer med valgt filter.': 'No invoices match the selected filters.',
  'Vis alle fakturaer': 'Show all invoices',
  'Sortert etter standard rekkefølge': 'Sorted by default order',
  Handlinger: 'Actions',
  Kopier: 'Copy',
  'Kopierer …': 'Copying …',
  'Kopier som ny faktura': 'Copy as new invoice',
  'Vi fikk ikke kopiert fakturaen.': 'Could not copy the invoice.',
  'Vises øverst til venstre på nye fakturaer, kreditnotaer, tilbud, pakksedler og purringer, og i selskapsvelgeren. Du finner den samme innstillingen under':
    'Shown at the top left on new invoices, credit notes, quotes, packing slips, and payment reminders, and in the company selector. You can also find the same setting under',
  'I selskapsvelgeren': 'In the company selector',
  'Gjeldende firmalogo': 'Current company logo',
  'Ingen firmalogo er lastet opp ennå.': 'No company logo uploaded yet.',
  'Slipp nytt bilde for å bytte': 'Drop a new image to replace',
  'Slipp firmalogo her, eller klikk for å velge bilde':
    'Drop company logo here, or click to choose an image',
  'PNG, JPEG eller WebP · maks 2 MB': 'PNG, JPEG, or WebP · max 2 MB',
  'Firmalogo på PDF': 'Company logo on PDF',
  'Ingen logo lastet opp': 'No logo uploaded',
  'Last opp firmalogo': 'Upload company logo',
  'Bytt logo': 'Replace logo',
  'Laster opp …': 'Uploading …',
  'Fjern logo': 'Remove logo',
  'Utseende på faktura-PDF': 'Invoice PDF style',
  'Utseende på PDF': 'PDF style',
  Kjøpertype: 'Buyer type',
  'Næringsdrivende (bokføringspliktig)': 'Business (bookkeeping entity)',
  'Privatperson (forbruker)': 'Private individual (consumer)',
  'Alle stiler oppfyller bokføringsforskriften § 5-1.':
    'All styles comply with Norwegian Bookkeeping Regulation § 5-1.',
  'Lagre som standard': 'Save as default',
  'Standard for selskapet': 'Company default',
  'Ren og nøytral, slik Myntos er satt opp fra start.':
    'Clean and neutral, as Myntos looks by default.',
  Moderne: 'Modern',
  'Nordisk grønntone, lys tabelltopp og betalingsboks.':
    'Nordic green accent, tinted table header, and payment box.',
  Klassisk: 'Classic',
  'Seriffskrift (Times) og doble regnskapslinjer.':
    'Serif typography (Times) and double accounting rules.',
  Minimalistisk: 'Minimalist',
  'Luftig oppsett med lette linjer og dempede ledetekster.':
    'Airy layout with light hairlines and muted labels.',
  Kontrast: 'Contrast',
  'Mørk marineblå tabelltopp, tydelige rader og markert sum.':
    'Deep navy table header, tinted rows, and bold total bar.',
  'Skjul detaljer': 'Hide details',
  'Velg standard utseende for nye fakturaer. Du kan fortsatt velge et annet utseende på enkeltfakturaer under Avansert, og allerede utstedte fakturaer beholder utseendet de ble utstedt med.':
    'Choose the default style for new invoices. You can still pick a different style for individual invoices under Advanced, and already issued invoices keep the style they were issued with.',

  // =========================================================================
  // /innkommende/: Incoming EHF & email invoices
  // =========================================================================
  'Behandle ubehandlede': 'Process unprocessed',
  'E-fakturainnstillinger': 'E-invoice settings',
  'Henter mottatte fakturaer og bilag …': 'Loading received invoices and vouchers …',
  'E-postfaktura': 'Email invoice',
  'Sikkerhet og godkjente avsendere': 'Security and approved senders',
  'E-postmottak er ikke aktivert i denne installasjonen ennå, men adressen er reservert for selskapet ditt.':
    'Email intake is not enabled in this installation yet, but the address is reserved for your company.',
  'Ta imot fakturaer og kvitteringer på denne e-postadressen':
    'Receive invoices and receipts at this email address',
  'Hvem får sende til innboksen?': 'Who can send to the inbox?',
  'Alle, med avsendervarsel': 'Anyone, with sender warning',
  ': alle kan sende, men ukjente eller mistenkelige avsendere merkes tydelig før bokføring.':
    ': anyone can send, but unknown or suspicious senders are clearly flagged before posting.',
  'Kun godkjente avsendere': 'Approved senders only',
  ': avviser automatisk e-post fra alle andre enn selskapets egne brukere og listen under.':
    ': automatically rejects emails from everyone except the company\'s own users and the list below.',
  ': avviser e-post med vedlegg fra ukjente avsendere. E-post uten PDF- eller bildevedlegg legges i Søppelpost i 30 dager, så du kan kontrollere og godkjenne nye avsendere.':
    ': rejects emails with attachments from unknown senders. Emails without a PDF or image attachment are placed in Spam for 30 days so you can review and approve new senders.',
  'Egne brukere (alltid godkjent)': 'Own users (always approved)',
  'Godkjente eksterne avsendere og domener': 'Approved external senders and domains',
  'Skriv inn en full e-postadresse (': 'Enter a full email address (',
  ') eller et domene (': ') or a domain (',
  'faktura@leverandor.no eller @leverandor.no': 'invoice@supplier.no or @supplier.no',
  'Ingen eksterne avsendere lagt til ennå.': 'No external senders added yet.',
  'Velg kilde for mottatte fakturaer': 'Select source for received invoices',
  'Kun e-faktura (EHF)': 'E-invoice (EHF) only',
  'Kun e-postfaktura': 'Email invoices only',
  'E-post og opplastet': 'Email and uploads',
  'Last opp bilag': 'Upload documents',
  'Slipp kvitteringer eller fakturaer her (PDF eller bilde, opptil 10 filer). De legger seg i Innboks og kan kobles direkte mot banken eller bokføres herfra.':
    'Drop receipts or invoices here (PDF or image, up to 10 files). They land in Inbox and can be matched straight against the bank or booked from here.',
  'Last opp kvitteringer eller fakturaer': 'Upload receipts or invoices',
  'Statusfilter for mottatte dokumenter': 'Status filter for received documents',
  'Søppelpost slettes automatisk etter 30 dager': 'Spam is deleted automatically after 30 days',
  'E-poster uten PDF- eller bildevedlegg fra ukjente eller ubekreftede avsendere konverteres til PDF og legges her. Åpne en e-post for å godkjenne avsenderen for fremtiden eller flytte den til Innboks.':
    'Emails without a PDF or image attachment from unknown or unverified senders are converted to PDF and placed here. Open an email to approve the sender for the future or move it to Inbox.',
  'Leverandør / Emne': 'Supplier / Subject',
  'Beløp / Fil': 'Amount / File',
  'Ingen mottatte dokumenter i denne visningen.': 'No received documents in this view.',
  'Gå til E-fakturainnstillinger →': 'Go to E-invoice settings →',
  'Neste ubehandlede': 'Next unprocessed',
  'Henter faktura …': 'Loading invoice …',
  '← Tilbake til innboks': '← Back to inbox',
  'Last ned EHF (XML)': 'Download EHF (XML)',
  Beløpssammendrag: 'Amount summary',
  'Behandling av e-faktura': 'E-invoice processing',
  'Se under Leverandørfakturaer': 'View under Supplier invoices',
  'Se i bilagsoversikten': 'View in voucher overview',
  'Neste ubehandlede →': 'Next unprocessed →',
  'Denne e-fakturaen er avvist og ligger ikke lenger under Nye. Den opprinnelige EHF-filen bevares likevel i regnskapet.':
    'This e-invoice has been rejected and is no longer listed under New. The original EHF file is still preserved in the accounts.',
  'Åpne på nytt': 'Reopen',
  'Du har lesetilgang for dette selskapet og kan se og laste ned fakturaen, men ikke bokføre eller avvise den.':
    'You have read-only access for this company and can view and download the invoice, but not post or reject it.',
  'Bokfør som bilag': 'Post as voucher',
  'Hvordan skal den bokføres?': 'How should it be posted?',
  'Ubetalt leverandørfaktura (konto 2400)': 'Unpaid supplier invoice (account 2400)',
  'Allerede betalt (bank eller kontant)': 'Already paid (bank or cash)',
  'Hva gjaldt fakturaen?': 'What was the invoice for?',
  'Velg konto direkte': 'Pick account directly',
  'Søk kontonr. eller navn, f.eks. 6600': 'Search account no. or name, e.g. 6600',
  'Vis kontoer i kontoplanen': 'Show chart of accounts',
  'Kontoer i kontoplanen': 'Accounts in chart of accounts',
  'Flere detaljer': 'More details',
  'Betalingsdetaljer (KID og kontonummer)': 'Payment details (KID and bank account)',
  'Inntektskonto: føres som innbetaling (debet bank/kontant, kredit konto).':
    'Income account: posted as incoming payment (debit bank/cash, credit account).',
  '+ Ny leverandør': '+ New supplier',
  'Hent fra Brreg': 'Look up in Brreg',
  'Treff i Enhetsregisteret': 'Matches in Brønnøysundregistrene',
  'Beløp i NOK (inkl. mva)': 'Amount in NOK (incl. VAT)',
  'Beløp i NOK (valgfritt)': 'Amount in NOK (optional)',
  'Valutakurs (valgfritt)': 'Exchange rate (optional)',
  'Kursdato (valgfritt)': 'Rate date (optional)',
  'Vedlegg i EHF': 'Attachments in EHF',
  'Faktura-PDF': 'Invoice PDF',
  'Krediterer faktura': 'Credits invoice',
  Tillegg: 'Charge',
  'KID / betalingsreferanse': 'KID / payment reference',
  'Bank (1920)': 'Bank account (1920)',
  'Kontant (1900)': 'Cash (1900)',
  'Knytt til leverandør automatisk (opprett hvis den ikke finnes)':
    'Link to supplier automatically (create if not found)',
  'Bokfør som ubetalt leverandørfaktura': 'Post as unpaid supplier invoice',
  'Avsender og sikkerhet': 'Sender and security',
  Avsender: 'Sender',
  'Vis tekniske detaljer': 'Show technical details',
  'Last ned original (.eml)': 'Download original (.eml)',
  'Automatisk KI-lesing av mottatte bilag': 'Automatic AI reading of received documents',
  'Les nye mottatte e-poster og opplastinger automatisk med KI (gjelder ikke Søppelpost)':
    'Automatically read new received emails and uploads with AI (excludes Spam)',
  'KI-nivå for automatisk lesing': 'AI level for automatic reading',
  'Lite (0 kr, anbefalt)': 'Lite (0 NOK, recommended)',
  Medium: 'Medium',
  Smart: 'Smart',
  Ultra: 'Ultra',
  'Bekreft avsender for fremtiden': 'Confirm sender for the future',
  'Godkjenn avsender': 'Approve sender',
  'Godkjenn hele domenet': 'Approve entire domain',
  'Konvertert fra e-posttekst': 'Converted from email body',
  'Mulig duplikat': 'Possible duplicate',
  'Identisk fil (samme filinnhold) finnes allerede i Innboks eller på et bokført bilag.':
    'An identical file (same file content) already exists in Inbox or on a posted voucher.',
  'Samme e-postinnhold er mottatt tidligere de siste 30 dagene.':
    'The same email content was received earlier within the last 30 days.',
  'Samme leverandør og fakturanummer finnes allerede i Innboks.':
    'The same supplier and invoice number already exist in Inbox.',
  'Samme leverandør, beløp og dato finnes allerede i Innboks.':
    'The same supplier, amount, and date already exist in Inbox.',
  'Åpne matchende mottatt dokument': 'Open matching received document',
  'Se bokført bilag': 'View posted voucher',
  'Avvis duplikat': 'Dismiss duplicate',
  'Kapasitet og midlertidig masseimport': 'Capacity and temporary bulk import',
  'Masseimport aktiv': 'Bulk import active',
  'Slå på 24 t masseimport (uten timegrense)': 'Enable 24 h bulk import (no hourly limit)',
  'Flere e-poster fra ukjent avsender venter i Søppelpost':
    'Multiple emails from an unknown sender are waiting in Spam',
  'E-posten hadde ikke PDF- eller bildevedlegg, så selve e-posten er lagret som PDF. Kontroller at selger, hva som er kjøpt og eventuell mva fremgår før du bokfører.':
    'The email did not include a PDF or image attachment, so the email body itself has been saved as a PDF. Verify the seller, what was purchased, and any VAT before posting.',
  'Denne e-posten uten PDF- eller bildevedlegg kom fra en ukjent eller ubekreftet avsender og ligger i karantene før den slettes automatisk etter 30 dager.':
    'This email without a PDF or image attachment came from an unknown or unverified sender and is quarantined before automatic deletion after 30 days.',
  'Godkjenn avsender og flytt til Innboks': 'Approve sender and move to Inbox',
  'Flytt til Innboks': 'Move to Inbox',
  'Åpne vedlegg': 'Open attachment',
  'Forhåndsvisning av mottatt vedlegg': 'Preview of received attachment',
  'Nettleseren kunne ikke vise PDF-en direkte. Bruk «Åpne vedlegg» eller «Last ned» over.':
    'Your browser could not display the PDF inline. Use "Open attachment" or "Download" above.',
  'Tekst i e-posten (kun ren tekst)': 'Email body (plain text only)',
  'Behandling av e-postfaktura': 'Email invoice processing',
  'Denne e-postfakturaen er avvist og ligger ikke lenger under Nye. Vedlegget bevares i regnskapet og kan åpnes på nytt ved behov.':
    'This email invoice has been rejected and is no longer listed under New. The attachment is preserved in the accounts and can be reopened if needed.',
  'Du har lesetilgang for dette selskapet og kan se og laste ned vedlegget, men ikke bokføre eller avvise fakturaen.':
    'You have read-only access for this company and can view and download the attachment, but not post or reject the invoice.',
  'Les vedlegg med KI': 'Read attachment with AI',
  'Avsender og vedlegg': 'Sender and attachment',
  'Last ned original e-post (.eml)': 'Download original email (.eml)',
  '.eml': '.eml',
  'Tekniske detaljer': 'Technical details',
  'PDF generert fra e-post': 'PDF generated from email',
  'Kontroller at selger, vare og eventuell mva fremgår.':
    'Check that seller, purchased item, and any VAT are shown.',
  'Nettleseren kunne ikke vise PDF-en direkte. Bruk «Åpne» eller «Last ned» over.':
    'Your browser could not display the PDF inline. Use "Open" or "Download" above.',
  'KI-analyse av vedlegg': 'AI attachment analysis',
  'KID / betalingsreferanse (valgfritt)': 'KID / payment reference (optional)',
  'Leverandørens kontonummer (valgfritt)': 'Supplier bank account number (optional)',

  // =========================================================================
  // /leverandorfaktura/: Supplier invoices, prepayments, currency revaluation
  // =========================================================================
  '+ Registrer leverandørfaktura': '+ Record supplier invoice',
  'Bokfør leverandørfakturaer og kreditnotaer mot konto 2400, og registrer betalinger her eller fra':
    'Post supplier invoices and credit notes to account 2400, and record payments here or from',
  'Seksjoner og relaterte sider': 'Sections and related pages',
  Forskuddsbetalinger: 'Prepayments',
  Valutavurdering: 'Currency revaluation',
  'Henter leverandørfakturaer …': 'Loading supplier invoices …',
  'Ubetalt leverandørgjeld': 'Unpaid accounts payable',
  '0 åpne fakturaer': '0 open invoices',
  'Forfalt til betaling': 'Overdue for payment',
  '0 forfalte fakturaer': '0 overdue invoices',
  'Åpne forskuddsbetalinger (1480 / 1570)': 'Open prepayments (1480 / 1570)',
  '0 åpne forskudd': '0 open prepayments',
  'Rollen din lar deg se leverandørfakturaene og åpne bilag, men ikke registrere nye fakturaer eller betalinger.':
    'Your role lets you view supplier invoices and open vouchers, but not record new invoices or payments.',
  'Filtrer leverandørfakturaer etter status': 'Filter supplier invoices by status',
  Ubetalte: 'Unpaid',
  Forfalte: 'Overdue',
  Betalte: 'Paid',
  'Ingen leverandørfakturaer å vise i denne visningen.':
    'No supplier invoices to show in this view.',
  'Registrer leverandørfaktura': 'Record supplier invoice',
  'Dette er en leverandørkreditnota': 'This is a supplier credit note',
  'En leverandørkreditnota reduserer kostnad og inngående mva og debiterer konto 2400 (Leverandørgjeld).':
    'A supplier credit note reduces expenses and input VAT and debits account 2400 (Accounts payable).',
  'Ingen leverandører er registrert ennå. Bruk «Ny leverandør» under eller legg til under':
    'No suppliers are registered yet. Use "New supplier" below or add one under',
  Parter: 'Parties',
  'Ny leverandør': 'New supplier',
  'Hentes automatisk fra Norges Bank': 'Fetched automatically from Norges Bank',
  'La valutakurs stå tom for å hente Norges Banks midkurs automatisk på fakturadatoen, eller oppgi kursen manuelt. Bilaget bokføres i NOK med valutainformasjon for SAF-T.':
    'Leave exchange rate blank to fetch Norges Bank\'s mid-rate automatically on the invoice date, or enter the rate manually. The voucher is posted in NOK with currency details for SAF-T.',
  'Opprett leverandør': 'Create supplier',
  'Adresse og land (valgfritt)': 'Address and country (optional)',
  Leverandørnavn: 'Supplier name',
  'Organisasjonsnummer (valgfritt)': 'Organisation number (optional)',
  '9 siffer': '9 digits',
  'Lagre leverandør': 'Save supplier',
  'Fylles automatisk fra fakturanummer og leverandør hvis den står tom':
    'Filled automatically from invoice number and supplier if left blank',
  Kostnadslinjer: 'Expense lines',
  'Oppgi brutto beløp i NOK (inkl. mva) på hver linje. Myntos beregner netto og inngående mva ut fra mva-koden på fakturadatoen.':
    'Enter the gross amount in NOK (incl. VAT) on each line. Myntos calculates net and input VAT from the VAT code on the invoice date.',
  'Vedlegg / bilag (valgfritt, PDF eller bilde)':
    'Attachment / voucher (optional, PDF or image)',
  'Registrer forskudd eller depositum betalt til en leverandør før fakturaen kommer (debet 1480 eller 1570, kredit 1920), og avregn beløpet mot leverandørfakturaer fra samme leverandør på konto 2400.':
    'Record a prepayment or deposit paid to a supplier before the invoice arrives (debit 1480 or 1570, credit 1920), and offset the amount against supplier invoices from the same supplier on account 2400.',
  'Beløp (NOK, uten mva)': 'Amount (NOK, excl. VAT)',
  Forskuddskonto: 'Prepayment account',
  '1480 Forskudd leverandør': '1480 Supplier prepayments',
  '1570 Andre fordringer / forskudd': '1570 Other receivables / prepayments',
  'Betalt fra konto': 'Paid from account',
  'Referanse / ordre (valgfritt)': 'Reference / order (optional)',
  'For eksempel Forskudd 50 % på vareleveranse':
    'For example, 50% prepayment on goods delivery',
  'Registrer forskuddsbetaling': 'Record prepayment',
  'Ingen forskuddsbetalinger registrert for valgt filter.':
    'No prepayments recorded for the selected filter.',
  'Årsavslutning: valutavurdering': 'Year-end closing: currency revaluation',
  'Vurder åpne kundefordringer (1500) og leverandørgjeld (2400) i utenlandsk valuta til Norges Banks sluttkurs per balansedato (regnskapsloven § 5-9). Urealisert valutagevinst føres kredit 8060 og urealisert valutatap føres debet 8160, uten mva.':
    'Revalue open accounts receivable (1500) and accounts payable (2400) in foreign currency at Norges Bank\'s closing rate as of the balance sheet date (Accounting Act § 5-9). Unrealised FX gain is credited to 8060 and unrealised FX loss is debited to 8160, without VAT.',
  'Forhåndsvis valutavurdering': 'Preview currency revaluation',
  'Åpne bilaget i bilagsregisteret': 'Open voucher in voucher register',
  'Urealisert valutagevinst (8060)': 'Unrealised FX gain (8060)',
  'Urealisert valutatap (8160)': 'Unrealised FX loss (8160)',
  'Netto valutaeffekt': 'Net currency effect',
  'Ingen åpne kundefordringer eller leverandørfakturaer i utenlandsk valuta per valgt dato.':
    'No open accounts receivable or supplier invoices in foreign currency as of the selected date.',
  'Åpne valutaposter': 'Open currency items',
  'Åpent beløp': 'Open amount',
  'Bokført NOK': 'Booked NOK',
  Sluttkurs: 'Closing rate',
  'Vurdert NOK': 'Revalued NOK',
  'Gevinst / tap': 'Gain / loss',
  'Bilagsforslag (debet = kredit, uten mva)': 'Suggested voucher (debit = credit, excl. VAT)',
  'Valutavurdering av åpne poster per 31.12': 'Currency revaluation of open items as of 31 Dec',
  'Bokfør valutavurdering': 'Post currency revaluation',

  // =========================================================================
  // /massefakturering/: Batch invoicing, customer groups, reminder schedule
  // =========================================================================
  'Utsendelse, kundegrupper og purreplan | Myntos':
    'Dispatch, customer groups, and reminder schedule | Myntos',
  'Utsendelse, kundegrupper og purreplan': 'Dispatch, customer groups, and reminder schedule',
  'Lag kundegrupper for massefakturering som utkast, styr planlagt purreløp etter norsk inkassolovgivning, eksporter til inkasso, lag delbare kundelenker med lesebekreftelse og last ned pakksedler.':
    'Create customer groups for batch invoicing as drafts, manage scheduled payment reminders under Norwegian debt collection law, export to debt collection, create shareable customer links with read receipts, and download packing slips.',
  'Henter utsendelse og purreplan …': 'Loading dispatch and reminder schedule …',
  'Rollen din lar deg se kundegrupper, purreplan, kundelenker og laste ned pakksedler, men ikke opprette utkast, endre purreplan eller sende dokumenter.':
    'Your role lets you view customer groups, reminder schedules, customer links, and download packing slips, but not create drafts, edit reminder schedules, or send documents.',
  'Seksjoner for utsendelse': 'Dispatch sections',
  'Kundegrupper og massefakturering': 'Customer groups and batch invoicing',
  'Purreplan og inkasso': 'Reminder schedule and debt collection',
  'Kundelenker, pakkseddel og e-post': 'Customer links, packing slip, and email',
  'Ny kundegruppe': 'New customer group',
  Gruppenavn: 'Group name',
  'F.eks. Årsmedlemmer eller Fastavtale': 'E.g. Annual members or Fixed contract',
  'Standard betalingsfrist (dager)': 'Default payment terms (days)',
  'Kort notat': 'Short note',
  'Opprett kundegruppe': 'Create customer group',
  Kundegrupper: 'Customer groups',
  'Ingen kundegrupper ennå. Opprett en gruppe over og legg til kunder.':
    'No customer groups yet. Create a group above and add customers.',
  'Massefakturer kundegruppe': 'Batch invoice customer group',
  'Lager ett fakturautkast per kunde i gruppen i samme operasjon. Fakturaene utstedes aldri automatisk. Du går gjennom og utsteder dem under «Faktura».':
    'Creates one invoice draft per customer in the group in a single operation. Invoices are never issued automatically. You review and issue them under "Invoices".',
  'Åpne utkast under Faktura →': 'Open drafts under Invoices →',
  'Velg kundegruppe': 'Select customer group',
  'Bruk gruppens standard': 'Use group default',
  'F.eks. KONT-2026': 'E.g. KONT-2026',
  'Merknad på faktura': 'Note on invoice',
  'Vises nederst på fakturaen': 'Displayed at the bottom of the invoice',
  'Fakturalinjer som legges på hvert utkast': 'Invoice lines added to each draft',
  'Opprett fakturautkast for gruppen': 'Create invoice drafts for the group',
  'Automatisk purreplan': 'Automatic reminder schedule',
  'Planen følger norske frister i inkassoforskriften §§ 1-2 og 1-3 og inkassoloven § 9: purregebyr tidligst 14 dager etter forfall og minst 14 dager mellom formell purring og inkassovarsel.':
    'The schedule follows Norwegian statutory deadlines under Debt Collection Regulation §§ 1-2 and 1-3 and Debt Collection Act § 9: reminder fees no earlier than 14 days after the due date, and at least 14 days between a formal reminder and a debt collection notice.',
  'Aktiver planlagt purreløp': 'Enable scheduled reminders',
  'Betalingspåminnelse (dager etter forfall)': 'Payment reminder (days after due date)',
  'Formell purring med gebyr (minst 14 dager)': 'Formal reminder with fee (at least 14 days)',
  'Inkassovarsel (minst 14 dager etter purring)':
    'Debt collection notice (at least 14 days after reminder)',
  'Beregn lovbestemt forsinkelsesrente automatisk':
    'Calculate statutory late payment interest automatically',
  'Send varsler på e-post via EØS-post når aktivert':
    'Send notices by email via EEA email when enabled',
  'Lagre purreplan': 'Save reminder schedule',
  'Forfalte fakturaer klare for neste varsel': 'Overdue invoices ready for next notice',
  'Forhåndsvisning av neste lovlige purresteg. Kjøring lagrer arkiv-PDF og bokfører eventuelt purregebyr og forsinkelsesrente på konto 1500 / 3900 / 8050.':
    'Preview of the next legally permitted reminder step. Running saves an archive PDF and posts any reminder fee and late payment interest to accounts 1500 / 3900 / 8050.',
  'Oppdater forfalte': 'Refresh overdue',
  'Kjør forfalte purringer nå': 'Run due reminders now',
  'Ingen forfalte fakturaer står klare for neste varsel i dag.':
    'No overdue invoices are ready for their next notice today.',
  Dager: 'Days',
  'Neste varsel': 'Next notice',
  Rente: 'Interest',
  'Oversendelse til inkasso': 'Transfer to debt collection',
  'Lager strukturert oversendelsespakke (JSON og norsk CSV) klar for Kravia, Kredinor, Intrum og Svea med hovedstol, gebyr, påløpte renter og purrehistorikk.':
    'Creates a structured transfer package (JSON and Norwegian CSV) ready for Kravia, Kredinor, Intrum, and Svea with principal, fees, accrued interest, and reminder history.',
  'Lag inkassopakke (JSON og CSV)': 'Build debt collection package (JSON and CSV)',
  'Last ned CSV for inkasso': 'Download CSV for debt collection',
  Skyldner: 'Debtor',
  Hovedstol: 'Principal',
  'Gebyr og renter': 'Fees and interest',
  Inkassoklar: 'Ready for collection',
  'Status for EØS-dokument-e-post': 'EEA document email status',
  'Sjekker …': 'Checking …',
  'Kundelenke, pakkseddel og e-postutsendelse': 'Customer link, packing slip, and email dispatch',
  'Velg en utstedt faktura eller et tilbud for å lage en delbar kundelenke til':
    'Select an issued invoice or quote to create a shareable customer link to',
  ', laste ned pakkseddel eller sende direkte via EØS-post.':
    ', download a packing slip, or send directly via EEA email.',
  'Faktura (utstedt)': 'Invoice (issued)',
  'Tilbud / ordrebekreftelse': 'Quote / order confirmation',
  'Velg dokument': 'Select document',
  'Gyldig i (dager)': 'Valid for (days)',
  'Lag kundelenke': 'Create customer link',
  'Last ned pakkseddel (uten priser)': 'Download packing slip (without prices)',
  'Last ned pakkseddel (med priser)': 'Download packing slip (with prices)',
  'Kundelenken vises bare denne gangen (bare en sjekksum lagres i databasen). Kopier den og send til kunden:':
    'The customer link is shown only once (only a checksum is stored in the database). Copy it and send it to the customer:',
  'Send på e-post via EØS-leverandør': 'Send by email via EEA provider',
  'Mottakerens e-postadresse': 'Recipient email address',
  'Fylles ut automatisk hvis tomt': 'Filled automatically if left blank',
  'Legg ved PDF (og ekstra vedlegg på faktura)': 'Attach PDF (and extra invoice attachments)',
  'Inkluder kundelenke med lesebekreftelse': 'Include customer link with read receipt',
  'Send dokument på e-post': 'Send document by email',
  'Kundelenker og lesebekreftelser': 'Customer links and read receipts',
  'Ingen kundelenker er opprettet ennå.': 'No customer links have been created yet.',
  Lesebekreftelse: 'Read receipt',
  'Svar på tilbud': 'Quote response',
  'E-postlogg for utsendte dokumenter': 'Email log for dispatched documents',
  'Ingen dokumenter er sendt via EØS-dokument-e-post ennå.':
    'No documents have been sent via EEA document email yet.',
  Mottaker: 'Recipient',

  // =========================================================================
  // /parter/: Customers and suppliers (counterparties)
  // =========================================================================
  'Hvem du handler med': 'Who you do business with',
  'Til kontantstrømmen': 'To cash flow',
  'Hold oversikt over kunder og leverandører til faktura, reskontro og SAF-T-eksport.':
    'Keep track of customers and suppliers for invoicing, subledgers, and SAF-T export.',
  'Henter kunder og leverandører …': 'Loading customers and suppliers …',
  'Sjekk i Brreg': 'Check in Brreg',
  'Kontrollsifferet sjekkes. Privatpersoner og utenlandske selskaper har ikke noe.':
    'The check digit is validated. Individuals and foreign companies do not have one.',
  'Leverandøren fakturerer med mva (sjekk mva-registeret)':
    'Supplier invoices with VAT (check the VAT Register)',
  'Nummeret settes automatisk, 10000 og oppover for kunder og 20000 for leverandører, og det kan ikke endres senere, fordi bokførte bilag viser til det.':
    'The number is assigned automatically, 10000 and up for customers and 20000 for suppliers, and cannot be changed later because posted vouchers reference it.',
  'Rollen din lar deg se listen og kjøre registerkontroll, men ikke endre parter.':
    'Your role lets you view the list and run registry checks, but not edit parties.',
  'Registrerte parter': 'Registered parties',
  'Kjør registerkontroll mot Brønnøysundregistrene for å oppdage konkurs, sletting, avvikling og leverandører som ikke er mva-registrert.':
    'Run a registry check against Brønnøysundregistrene to detect bankruptcy, deregistration, liquidation, and suppliers that are not VAT-registered.',
  'Anta mva på alle leverandører': 'Assume VAT on all suppliers',
  'Registerkontroll (Brreg / MVA)': 'Registry check (Brreg / VAT)',
  Registerkontroll: 'Registry check',
  'Ingen registrert ennå. Den første kunden eller leverandøren legges til i skjemaet.':
    'None registered yet. Add your first customer or supplier in the form.',

  // =========================================================================
  // /produkter/: Product catalogue
  // =========================================================================
  'Varer og tjenester': 'Goods and services',
  'Legg inn varer og tjenester du fakturerer ofte. Når du velger et produkt på en fakturalinje, fylles beskrivelse, enhet, pris eks. mva, mva-kode og salgskonto inn automatisk.':
    'Add goods and services you invoice frequently. When you select a product on an invoice line, the description, unit, price excl. VAT, VAT code, and revenue account are filled in automatically.',
  'Henter produktregisteret …': 'Loading product catalogue …',
  'Nytt produkt': 'New product',
  'Produktnr.': 'Product no.',
  'Auto (1001 …)': 'Automatic (1001 …)',
  'F.eks. Konsulenttime': 'E.g. Consulting hour',
  'Pris eks. mva (kr)': 'Price excl. VAT (NOK)',
  'Kostpris eks. mva': 'Cost price excl. VAT',
  'Aktivt produkt (synlig i fakturaskjemaet)': 'Active product (visible in the invoice form)',
  'Lagre produkt': 'Save product',
  'Endringer eller sletting i produktregisteret påvirker aldri allerede utstedte fakturaer.':
    'Changes or deletions in the product catalogue never affect already issued invoices.',
  'Rollen din lar deg se produktregisteret, men ikke endre det.':
    'Your role lets you view the product catalogue, but not edit it.',
  'Søk etter nr., navn eller beskrivelse …': 'Search by no., name, or description …',
  'Søk i produkter': 'Search products',
  Dekning: 'Margin',
  'Mva / konto': 'VAT / account',
  'Ingen produkter funnet. Legg til ditt første produkt i skjemaet til venstre.':
    'No products found. Add your first product in the form on the left.',

  // =========================================================================
  // /tilbud/: Quotes and order confirmations
  // =========================================================================
  'Tilbud og ordrebekreftelse | Myntos': 'Quotes and order confirmations | Myntos',
  'Tilbud og ordrebekreftelse': 'Quotes and order confirmations',
  'Skriv tilbud med svarfrist eller ordrebekreftelser med forventet leveringsdato. Tilbud og ordrebekreftelser bokføres ikke i regnskapet, og kan gjøres om til fakturautkast med ett klikk.':
    'Write quotes with a response deadline or order confirmations with an expected delivery date. Quotes and order confirmations are not posted to the accounts and can be converted into invoice drafts in one click.',
  'Åpne fakturautkast i Faktura →': 'Open invoice draft in Invoices →',
  'Henter tilbud og ordrer …': 'Loading quotes and orders …',
  'Rollen din lar deg lese og laste ned tilbud og ordrebekreftelser, men ikke opprette eller endre dem.':
    'Your role lets you read and download quotes and order confirmations, but not create or edit them.',
  'Nytt tilbud eller ordrebekreftelse': 'New quote or order confirmation',
  Tilbud: 'Quote',
  Ordrebekreftelse: 'Order confirmation',
  'Språk på PDF': 'PDF language',
  'F.eks. kontaktperson eller prosjekt': 'E.g. contact person or project',
  'Svarfrist (gyldig til)': 'Response deadline (valid until)',
  Kundenavn: 'Customer name',
  'F.eks. Fjord Design AS': 'E.g. Fjord Design AS',
  'Postnr.': 'Postal code',
  Bedriftskunde: 'Business customer',
  Innledningstekst: 'Introduction text',
  Dokumentrabatt: 'Document discount',
  'Sum linjer eks. mva': 'Line total excl. VAT',
  'Totalt inkl. mva': 'Total incl. VAT',
  'Tøm skjema': 'Clear form',
  'Oversikt over tilbud og ordrer': 'Overview of quotes and orders',
  'Søk etter nr., kunde eller tekst …': 'Search by no., customer, or text …',
  'Søk i tilbud og ordrer': 'Search quotes and orders',
  'Filtrer på dokumenttype': 'Filter by document type',
  'Alle typer': 'All types',
  'Filtrer på status': 'Filter by status',
  Akseptert: 'Accepted',
  Utløpt: 'Expired',
  Fakturert: 'Invoiced',
  'Dato / frist': 'Date / deadline',
  'Ingen tilbud eller ordrebekreftelser ennå. Lag ditt første tilbud i skjemaet over.':
    'No quotes or order confirmations yet. Create your first quote in the form above.',
  'Forhåndsvisning av PDF': 'PDF preview',
  'Forhåndsvisning av tilbud eller ordrebekreftelse': 'Preview of quote or order confirmation',

  // =========================================================================
  // /vis-dokument/: Public customer document viewer
  // =========================================================================
  'Vis dokument | Myntos': 'View document | Myntos',
  'Henter dokumentet …': 'Loading document …',
  'Dokumentlenken virker ikke': 'The document link does not work',
  'Denne lenken er ugyldig, utløpt eller trukket tilbake av avsender. Ta kontakt med bedriften som sendte dokumentet for å få en ny lenke.':
    'This link is invalid, expired, or revoked by the sender. Contact the business that sent the document to request a new link.',
  Betalingsinformasjon: 'Payment information',
  Detaljer: 'Details',
  Innledning: 'Introduction',
  'Merknad og vilkår': 'Notes and terms',
  'Tilleggsdokumenter som hører til denne fakturaen.':
    'Additional documents attached to this invoice.',
  'Svar på tilbudet': 'Respond to the quote',
  'Bekreft om du vil akseptere eller avslå tilbudet. Svaret registreres direkte hos avsender.':
    'Confirm whether you want to accept or decline the quote. Your response is recorded directly with the sender.',
  'Navn på den som svarer': 'Name of respondent',
  'Kommentar eller begrunnelse': 'Comment or reason',
  'Aksepter tilbud': 'Accept quote',
  'Avslå tilbud': 'Decline quote',

  // =========================================================================
  // Dynamic JS UI strings across all 10 pages & helper modules
  // =========================================================================
  // --- faktura.astro & peppol.ts & purring.ts ---
  'Avklaring fra KI': 'AI clarification',
  'Betalingspåminnelse har alltid 0,00 kr i purregebyr.':
    'A payment reminder always has a 0.00 NOK reminder fee.',
  'Beskriv salget under «Linjer», eller skriv linjene selv.':
    'Describe the sale under "Lines", or enter the lines yourself.',
  'Skriv inn linjene under «Linjer».': 'Enter the lines under "Lines".',
  'Betalt i NOK': 'Paid in NOK',
  'Bruk automatisk KID': 'Use automatic KID',
  'Bilaget blir stående, og det føres et bilag som nuller det ut slik at kreditnotaen kan utbetales på nytt.':
    'The voucher remains in place, and an offsetting voucher is posted so the credit note can be refunded again.',
  'Bilaget blir stående, og det føres et bilag som nuller det ut. Fakturaen står da ubetalt med beløpet igjen, og den riktige innbetalingen registreres på nytt.':
    'The voucher remains in place, and an offsetting voucher is posted. The invoice then reverts to unpaid with the amount remaining, and the correct payment can be recorded again.',
  'Bokfører tapsføring …': 'Posting bad debt write-off …',
  'Delkreditnotaen må ha minst en linje.': 'A partial credit note must have at least one line.',
  'Den er bokført i regnskapet.': 'It has been posted to the accounts.',
  'Den går rett inn i kundens regnskapssystem og kan ikke kalles tilbake.':
    'It goes straight into the customer\'s accounting system and cannot be recalled.',
  'Det er ført, men listen ble ikke hentet på nytt. Last inn siden for å se den.':
    'It has been posted, but the list could not be refreshed. Reload the page to see it.',
  'Din egen KID. Kontrollsifferet kontrolleres mot mod10 og mod11 når du lagrer.':
    'Your own KID reference. The check digit is validated against mod10 and mod11 when you save.',
  'E-faktura (EHF) er aktivert. Du kan nå utstede og sende fakturaen som EHF.':
    'E-invoicing (EHF) is activated. You can now issue and send the invoice as EHF.',
  'E-faktura (EHF) er aktivert. Fakturaer til bedrifter som kan ta imot e-faktura, sendes nå automatisk som EHF når du utsteder.':
    'E-invoicing (EHF) is activated. Invoices to businesses that can receive e-invoices are now sent automatically as EHF when you issue them.',
  'EHF-filen er laget og lagret sammen med PDF-en. Filene sendes for hånd.':
    'The EHF file has been generated and saved alongside the PDF. Send the files manually.',
  'EHF-filen er laget, men ikke sendt. Send den med «Send som EHF» når du er klar.':
    'The EHF file has been generated, but not sent. Send it with "Send as EHF" when you are ready.',
  'EHF-filen er laget, men kunden har ikke organisasjonsnummer, så send PDF-en selv.':
    'The EHF file has been generated, but the customer has no organisation number, so send the PDF yourself.',
  'PDF-en er lagret sammen med bilaget.': 'The PDF has been saved with the voucher.',
  'PDF-en og EHF-filen er lagret sammen med bilaget.':
    'The PDF and EHF file have been saved with the voucher.',
  'Fakturaen lagres likevel med kjøperen slik du skrev den.':
    'The invoice will still be saved with the buyer as you entered it.',
  'Fakturarabatt må være et gyldig tall.': 'Invoice discount must be a valid number.',
  'Valutakurs må være et gyldig tall.': 'Exchange rate must be a valid number.',
  'Fakturaer til bedrifter som kan ta imot e-faktura, sendes som EHF når de utstedes, rett inn i kundens regnskapssystem, adressert til kundens organisasjonsnummer. Kunder som ikke kan ta imot EHF, får PDF-en fra deg.':
    'Invoices to businesses that can receive e-invoices are sent as EHF upon issue, straight into the customer\'s accounting system, addressed to their organisation number. Customers that cannot receive EHF receive the PDF from you.',
  'Fikk ikke aktivert e-faktura akkurat nå. Prøv igjen.':
    'Could not activate e-invoicing right now. Please try again.',
  'Firmalogoen er lastet opp og legges på nye faktura-PDF-er og i selskapsvelgeren.':
    'The company logo has been uploaded and will appear on new invoice PDFs and in the company selector.',
  'Firmalogoen kan være maks 2 MB.': 'The company logo may be at most 2 MB.',
  'Firmalogoen er fjernet.': 'The company logo has been removed.',
  'Foreslått av': 'Suggested by',
  'Foreslått av KI': 'Suggested by AI',
  'Forfalt nå': 'Due now',
  'Forhåndsvisningen feilet.': 'Preview failed.',
  'Gjenstående hovedstol': 'Remaining principal',
  'Gjenstående krediterbart': 'Remaining creditable',
  'Gjenstår i NOK (1500)': 'Remaining in NOK (1500)',
  'Gjenstår å utbetale': 'Remaining to refund',
  'Henter purringsstatus …': 'Loading reminder status …',
  'Ikke forfalt': 'Not due',
  'Innbetalingen ble ikke registrert.': 'The payment was not recorded.',
  'Ingen aktive faste fakturaer er forfalt per i dag.':
    'No active recurring invoices are due as of today.',
  'Ingen registrerte kunder ennå': 'No registered customers yet',
  'Ingenting utstedes før du har sett fakturaen over. Utkastet lagres i det du gjør det.':
    'Nothing is issued until you have reviewed the invoice. The draft is saved when you do.',
  'Kontroller alt som er merket KI. Det er du som utsteder fakturaen.':
    'Review everything marked AI. You are responsible for issuing the invoice.',
  'Kopier linjene fra forrige utkast': 'Copy lines from previous draft',
  'Krediteringen feilet.': 'Credit note failed.',
  'Kunden kan ikke ta imot e-faktura (EHF), så last ned PDF-en og send den selv.':
    'The customer cannot receive e-invoices (EHF), so download the PDF and send it yourself.',
  'Kunne ikke fjerne logoen.': 'Could not remove the logo.',
  'Kunne ikke lagre den faste fakturaen.': 'Could not save the recurring invoice.',
  'Kunne ikke laste opp logoen.': 'Could not upload the logo.',
  'Kunne ikke oppdatere malen.': 'Could not update the template.',
  'Kunne ikke opprette forfalte utkast.': 'Could not generate due drafts.',
  'Kunne ikke opprette utkast.': 'Could not create draft.',
  'Kunne ikke slette malen.': 'Could not delete the template.',
  'Lager forhåndsvisningen …': 'Generating preview …',
  'Låst valutakurs': 'Locked exchange rate',
  'Opprett utkast nå': 'Create draft now',
  'Opprinnelig beløp': 'Original amount',
  'Opprinnelig fakturabeløp': 'Original invoice amount',
  Pauset: 'Paused',
  'Prosentrabatt (%)': 'Percentage discount (%)',
  'Purregebyr kan ikke legges på dette varselet (0,00 kr).':
    'A reminder fee cannot be added to this notice (0.00 NOK).',
  'Purregebyret må være et beløp på 0,00 eller mer.':
    'The reminder fee must be an amount of 0.00 or more.',
  'Purringen ble ikke opprettet.': 'Could not create the reminder.',
  'Registrer en kunde først før du oppretter en fast faktura.':
    'Register a customer first before creating a recurring invoice.',
  'Reverseringen feilet.': 'Reversal failed.',
  'Rett det som står over før du utsteder. Ingenting er utstedt, og utkastet ligger trygt.':
    'Fix the items above before issuing. Nothing has been issued, and your draft is safely saved.',
  'Selskapet er bekreftet i Altinn. Trykk på knappen under for å aktivere e-faktura med en gang.':
    'The company is verified in Altinn. Click the button below to activate e-invoicing right away.',
  'Selskapet er ikke mva-registrert på tapsføringsdatoen, så hele beløpet føres som tap på konto 7830.':
    'The company is not VAT-registered on the write-off date, so the entire amount is posted as a loss to account 7830.',
  'Selskapet må være satt opp for e-faktura (EHF) før det kan utstede fakturaer til andre bedrifter. Oppsettet gjelder bare sending.':
    'The company must be set up for e-invoicing (EHF) before it can issue invoices to other businesses. This setup applies only to sending.',
  'Sending av e-faktura er ikke satt opp i denne installasjonen av Myntos, så filen sendes for hånd.':
    'E-invoice dispatch is not configured in this Myntos installation, so send the file manually.',
  'Sendingen feilet.': 'Sending failed.',
  'Sletting feilet.': 'Deletion failed.',
  'Settes automatisk når fakturaen utstedes: utstedelsesdato, fakturanummer og et kontrollsiffer.':
    'Generated automatically when the invoice is issued: issue date, invoice number, and a check digit.',
  'Skriv beløpet i NOK som kom inn, for eksempel 1 250,00.':
    'Enter the amount in NOK that arrived, for example 1 250.00.',
  'Skriv beløpet som ble utbetalt, for eksempel 1 250,00.':
    'Enter the amount that was paid out, for example 1 250.00.',
  'Skriv datoen pengene ble utbetalt.': 'Enter the date the funds were paid out.',
  'Skriv datoen pengene kom.': 'Enter the date the funds arrived.',
  'Skriv noen ord om hva som ble solgt, så foreslår vi linjene.':
    'Write a few words about what was sold and we will suggest the lines.',
  'Skriv nummeret, så henter vi navn og adresse fra Enhetsregisteret.':
    'Enter the number and we will fetch the name and address from Enhetsregisteret.',
  'Slår opp i Enhetsregisteret …': 'Looking up in Enhetsregisteret …',
  'Steg 1: Bekreft selskapet med ID-porten så bare de som kan handle for selskapet kan sende fakturaer i dets navn. Steg 2: Kom tilbake hit og aktiver e-faktura med ett klikk.':
    'Step 1: Verify the company with ID-porten so only authorised representatives can send invoices in its name. Step 2: Return here and activate e-invoicing in one click.',
  'Står igjen': 'Remaining',
  'Står igjen i NOK (1500)': 'Remaining in NOK (1500)',
  Tapsføring: 'Bad debt write-off',
  'Tapsføringen feilet.': 'Bad debt write-off failed.',
  Tapsført: 'Written off',
  'Tilbakefører mva forholdsmessig på avgiftspliktige linjer (konto 2710). Purregebyr og renter føres uten mva.':
    'Reverses VAT proportionally on taxable lines (account 2710). Reminder fees and interest are posted without VAT.',
  'Totalt utestående': 'Total outstanding',
  'Totalt å betale': 'Total to pay',
  'Utestående som tapsføres': 'Outstanding amount to write off',
  'Utbetalingen ble ikke registrert.': 'The payout was not recorded.',
  'Utbetalt i NOK': 'Paid out in NOK',
  'Utkastet er lagret. Endre det du vil, og se over på nytt.':
    'Draft saved. Edit whatever you need and review again.',
  'Utkastet er lagret. Fakturaen kan ikke utstedes slik den står nå.':
    'Draft saved. The invoice cannot be issued as it currently stands.',
  'Utsted delkreditnota': 'Issue partial credit note',
  'Utsted full kreditnota': 'Issue full credit note',
  'Utstedelsen feilet.': 'Issuing failed.',
  'Vi fikk ikke fylt ut fakturaen.': 'Could not fill in the invoice.',
  'Vi fikk ikke hentet purringer for fakturaen.': 'Could not load reminders for the invoice.',
  'Vi fikk ikke laget linjene.': 'Could not generate the lines.',
  'Vi fikk ikke lagret.': 'Could not save.',
  'Vi fikk ikke lagret kunden.': 'Could not save the customer.',
  'Vi fikk ikke lagret kunden. Fakturaen lagres likevel med kjøperen slik du skrev den.':
    'Could not save the customer. The invoice will still be saved with the buyer as you entered it.',
  'Vi fikk ikke vist PDF-en her.': 'Could not display the PDF here.',
  'Vi fikk ikke vist PDF-en her. Last den ned i stedet.':
    'Could not display the PDF here. Download it instead.',
  'Utkastet er lagret. Les gjennom, så utsteder du den herfra.':
    'Draft saved. Review it and issue from here.',
  'Utstedelse er endelig: fakturaen får nummer i en ubrutt serie, bokføres, og kan etterpå bare rettes med kreditnota.':
    'Issuing is final: the invoice receives a number in an unbroken sequence, is posted to the accounts, and can thereafter only be corrected with a credit note.',
  'Velg en PNG- eller JPEG-fil først.': 'Choose a PNG or JPEG file first.',
  'Vi fikk ikke slått opp nummeret. Du kan skrive navn og adresse selv.':
    'Could not look up the number. You can enter the name and address manually.',
  'Endre utkast': 'Edit draft',
  'Åpne utkast': 'Open draft',
  'Lukk utkast': 'Close draft',
  'Vis PDF': 'Show PDF',
  'Skjul PDF': 'Hide PDF',
  'Dokument og betaling': 'Document and payment',
  'Ingen linjer ennå.': 'No lines yet.',
  'Merknad og merking': 'Notes and markings',
  Fakturautkast: 'Invoice draft',
  Kreditnotadato: 'Credit note date',
  'Kreditnota totalt': 'Credit note total',
  Krediterer: 'Credits',
  'Kreditert av': 'Credited by',
  Næringsdrivende: 'Business',
  'Linjesum eks. mva': 'Line subtotal excl. VAT',
  'Utbetalt / refundert': 'Paid out / refunded',
  Utbetalinger: 'Payouts',
  'Valuta og kurs': 'Currency and exchange rate',
  'E-faktura (EHF)': 'E-invoice (EHF)',
  'Registrer innbetaling': 'Record payment',
  Purringer: 'Reminders',
  'Vi fikk ikke hentet fakturaene.': 'Could not load invoices.',
  'Kreditnota (utbetalt)': 'Credit note (refunded)',
  'Kreditnota (delvis utbetalt)': 'Credit note (partially refunded)',
  'Delvis betalt, forfalt': 'Partially paid, overdue',
  stk: 'pcs',
  time: 'hour',
  timer: 'hours',
  dag: 'day',
  dager: 'days',
  uke: 'week',
  måned: 'month',
  år: 'year',
  tonn: 'tonnes',
  liter: 'litres',
  meter: 'metres',
  kvadratmeter: 'sq. m',
  kubikkmeter: 'cu. m',
  kilometer: 'km',
  sett: 'set',
  par: 'pair',
  'Hva er solgt?': 'What was sold?',
  'Legg til fra produktregister …': 'Add from product catalogue …',
  'Oppdater fast faktura': 'Update recurring invoice',
  'Ikke mva-registrert': 'Not VAT-registered',
  'Delvis betalt': 'Partially paid',
  'Utsted og send som EHF': 'Issue and send as EHF',
  'Send EHF på nytt': 'Resend EHF',
  'Sendt som EHF': 'Sent as EHF',
  'Levert som EHF': 'Delivered as EHF',
  'EHF kom ikke fram': 'EHF delivery failed',
  'EHF-en er levert til kundens system.': 'The EHF invoice has been delivered to the customer\'s system.',
  'EHF-en er sendt. Vi venter på kvittering fra kundens system.':
    'The EHF invoice has been sent. Waiting for confirmation from the customer\'s system.',
  'Last ned PDF-en når den er utstedt, og send den selv.':
    'Download the PDF once issued and send it yourself.',
  'Registrer for e-faktura': 'Register for e-invoicing',
  'Slå på mottak av e-faktura': 'Turn on e-invoice receipt',
  'Slå av mottak av e-faktura': 'Turn off e-invoice receipt',
  'Bokfører bilag (D 1500 Kundefordringer, K 3900 purregebyr og K 8050 forsinkelsesrente, mva-fritt) og legger PDF-en ved bilaget.':
    'Posts a voucher (D 1500 Accounts receivable, C 3900 reminder fee, and C 8050 late payment interest, VAT-free) and attaches the PDF to the voucher.',
  'Bokfører bilag (D 1500 Kundefordringer, K 3900 purregebyr, mva-fritt) og legger PDF-en ved bilaget.':
    'Posts a voucher (D 1500 Accounts receivable, C 3900 reminder fee, VAT-free) and attaches the PDF to the voucher.',
  'Bokfører bilag (D 1500 Kundefordringer, K 8050 forsinkelsesrente, mva-fritt) og legger PDF-en ved bilaget.':
    'Posts a voucher (D 1500 Accounts receivable, C 8050 late payment interest, VAT-free) and attaches the PDF to the voucher.',
  'Kan sendes når som helst etter forfallsdato. Ingen purregebyr, valgfri forsinkelsesrente.':
    'Can be sent any time after the due date. No reminder fee; optional late payment interest.',
  'Kan sendes tidligst 14 dager etter forfallsdato, med minst 14 dagers betalingsfrist og lovpålagt varseltekst (inkassoloven § 9).':
    'Can be sent no earlier than 14 days after the due date, with at least a 14-day payment deadline and statutory notice wording (Debt Collection Act § 9).',
  'Lagrer arkivert PDF uten nytt bilag i regnskapet (gebyr og rente er 0,00 kr).':
    'Saves an archived PDF without creating a new voucher in the accounts (fee and interest are 0.00 NOK).',
  'Opprett betalingspåminnelse og lag PDF': 'Create payment reminder and generate PDF',
  'Opprett inkassovarsel og lag PDF': 'Create debt collection notice and generate PDF',
  'Purregebyr krever minst 14 dager etter forfallsdato og minst 14 dagers ny betalingsfrist (inkassoforskriften § 1-2).':
    'A reminder fee requires at least 14 days past the due date and at least a 14-day new payment deadline (Debt Collection Regulation § 1-2).',
  'Purring / inkassovarsel': 'Reminder / debt collection notice',

  // --- tilbud.astro ---
  'Forhåndsvis PDF': 'Preview PDF',
  'Henter PDF …': 'Loading PDF …',
  'Kunne ikke hente PDF.': 'Could not load PDF.',
  'Kunne ikke hente tilbud og ordrer.': 'Could not load quotes and orders.',
  'Kunne ikke lagre dokumentet.': 'Could not save the document.',
  'Kunne ikke oppdatere status.': 'Could not update status.',
  'Kunne ikke opprette fakturautkast fra tilbudet.':
    'Could not create invoice draft from the quote.',
  'Kunne ikke slette utkastet.': 'Could not delete the draft.',
  'Lagrer endringer …': 'Saving changes …',
  'Lagrer utkast …': 'Saving draft …',
  'Marker utløpt': 'Mark expired',
  'Nettleseren din viser ikke PDF direkte inne på siden. Bruk «Last ned PDF» i stedet.':
    'Your browser does not display PDFs inline. Use "Download PDF" instead.',
  'Skriv en gyldig prosentrabatt mellom 0 og 100.':
    'Enter a valid percentage discount between 0 and 100.',
  'Skriv et gyldig rabattbeløp i kroner eks. mva.':
    'Enter a valid discount amount in NOK excl. VAT.',
  'Skriv inn kunde manuelt': 'Enter customer manually',
  'Utkastet er fylt ut fra forespørselen din. Kontroller feltene før du lagrer.':
    'The draft has been filled from your request. Review the fields before saving.',
  'Velg en registrert kunde eller fyll inn kundenavn.':
    'Select a registered customer or enter a customer name.',
  'Åpne i Faktura →': 'Open in Invoices →',
  'Legg til produkt …': 'Add product …',
  'Opprett fakturautkast →': 'Create invoice draft →',
  'Oppretter fakturautkast …': 'Creating invoice draft …',
  'Vare eller tjeneste': 'Product or service',

  // --- massefakturering.astro & portal.ts ---
  'Beskrivelse, f.eks. Årskontingent 2026': 'Description, e.g. Annual membership fee 2026',
  'Ingen forfalte ubetalte fakturaer å eksportere.': 'No overdue unpaid invoices to export.',
  'Ingen kundegrupper ennå': 'No customer groups yet',
  'Ingen kunder i gruppen ennå.': 'No customers in the group yet.',
  'Ingen tilbud eller ordrer ennå': 'No quotes or orders yet',
  'Ingen utstedte fakturaer ennå': 'No issued invoices yet',
  'Kontroller antall og pris på fakturalinjene.':
    'Check the quantity and price on the invoice lines.',
  'Kunne ikke fjerne kunden.': 'Could not remove the customer.',
  'Kunne ikke hente forfalte fakturaer.': 'Could not load overdue invoices.',
  'Kunne ikke kjøre forfalte purringer.': 'Could not run due reminders.',
  'Kunne ikke lage inkassopakke.': 'Could not build debt collection package.',
  'Kunne ikke lage kundelenke.': 'Could not create customer link.',
  'Kunne ikke lagre purreplanen.': 'Could not save the reminder schedule.',
  'Kunne ikke laste ned pakkseddel.': 'Could not download packing slip.',
  'Kunne ikke legge til kunden.': 'Could not add the customer.',
  'Kunne ikke opprette fakturautkast.': 'Could not create invoice drafts.',
  'Kunne ikke opprette kundegruppen.': 'Could not create the customer group.',
  'Kunne ikke sende dokumentet på e-post.': 'Could not send the document by email.',
  'Kunne ikke slette kundegruppen.': 'Could not delete the customer group.',
  'Skriv inn et gruppenavn.': 'Enter a group name.',
  'Velg en kundegruppe først.': 'Select a customer group first.',
  'Velg et dokument for å laste ned pakkseddel.': 'Select a document to download a packing slip.',
  'Velg et dokument å dele først.': 'Select a document to share first.',
  'Velg et dokument å sende.': 'Select a document to send.',
  'Slett gruppe': 'Delete group',
  'Trekk tilbake': 'Revoke',
  'Ikke åpnet ennå': 'Not opened yet',
  'Åpnet 1 gang': 'Opened 1 time',
  'Venter på svar': 'Awaiting response',
  'Betalingspåminnelse må komme før formell purring.':
    'Payment reminder must come before formal reminder.',
  'Betalingspåminnelse må ligge mellom 1 og 180 dager etter forfallsdato.':
    'Payment reminder must be between 1 and 180 days after the due date.',
  'Inkassovarsel kan tidligst planlegges 14 dager etter forfallsdato (inkassoloven § 9).':
    'Debt collection notice can be scheduled no earlier than 14 days after the due date (Debt Collection Act § 9).',
  'Inkassovarsel må planlegges minst 14 dager etter formell purring (inkassoforskriften § 1-3).':
    'Debt collection notice must be scheduled at least 14 days after the formal reminder (Debt Collection Regulation § 1-3).',
  'Purring med purregebyr kan tidligst planlegges 14 dager etter forfallsdato (inkassoforskriften § 1-2).':
    'Formal reminder with fee can be scheduled no earlier than 14 days after the due date (Debt Collection Regulation § 1-2).',

  // --- vis-dokument.astro ---
  'Betalt i sin helhet': 'Paid in full',
  'Dokumentlenken er ugyldig, utløpt eller trukket tilbake.':
    'The document link is invalid, expired, or revoked.',
  'Gjenstående å betale': 'Remaining to pay',
  'Kunne ikke laste ned PDF-dokumentet.': 'Could not download the PDF document.',
  'Kunne ikke laste ned vedlegget.': 'Could not download the attachment.',
  'Lenken mangler dokumentkode. Sjekk at du åpnet hele lenken fra avsender.':
    'The link is missing a document code. Check that you opened the full link from the sender.',
  'Oppgi navnet ditt før du sender svaret.': 'Enter your name before submitting your response.',
  'Svarfristen har utløpt': 'The response deadline has expired',
  'Ta kontakt med avsender dersom du ønsker et oppdatert tilbud.':
    'Contact the sender if you would like an updated quote.',
  'Tilbudet er akseptert': 'The quote has been accepted',
  'Tilbudet er avslått': 'The quote has been declined',
  'Vi fikk ikke registrert svaret ditt. Prøv igjen.':
    'We could not record your response. Please try again.',
  'Å betale inkl. mva': 'Amount due incl. VAT',

  // --- parter.astro & register.ts ---
  'Mva-registrert': 'VAT-registered',
  'Ikke i mva-registeret': 'Not in VAT Register',
  'Skriv inn et 9-sifret organisasjonsnummer først.':
    'Enter a 9-digit organisation number first.',
  'Endre navn': 'Edit name',
  'Gateadresse (valgfritt)': 'Street address (optional)',
  'E-post (faktura) (valgfritt)': 'Email (invoicing) (optional)',
  'E-post (faktura)': 'Email (invoicing)',
  'Brukes som standard ved utsending av faktura, tilbud og purring på e-post.':
    'Used as the default when sending invoices, quotes, and payment reminders by email.',
  'Søk på navn, e-post, orgnr eller nr.': 'Search by name, email, org. no., or no.',
  'F.eks. Storgata 1': 'E.g. Storgata 1',
  'Standard fakturaspråk (valgfritt)': 'Default invoice language (optional)',
  'Standard (norsk bokmål)': 'Default (Norwegian Bokmål)',
  'Norsk (bokmål)': 'Norwegian (Bokmål)',
  Engelsk: 'English',
  'Brukes som forvalg på faktura og tilbud til kunden.':
    'Used as the default language on invoices and quotes for this customer.',
  'Type og nummer kan ikke endres på en registrert part.':
    'Type and number cannot be changed on a registered party.',
  'Adresse og land': 'Address and country',
  'Standard fakturaspråk: Engelsk': 'Default invoice language: English',
  'Referanse på fakturaer': 'References on invoices',
  'Standard «Deres referanse» (valgfritt)': 'Default “Your reference” (optional)',
  'Standard «Deres referanse»': 'Default “Your reference”',
  'F.eks. kostnadssted, ansvarsnummer eller kontaktperson':
    'E.g. cost centre, budget code or contact person',
  'Standard bestillingsnummer (PO) (valgfritt)': 'Default PO number (optional)',
  'Standard bestillingsnummer (PO)': 'Default PO number',
  'F.eks. innkjøpsordren for en rammeavtale': 'E.g. the purchase order for a framework agreement',
  'Bare når kunden bruker samme bestillingsnummer hver gang.':
    'Only when the customer uses the same PO number every time.',
  'Bestillingsnummer (PO)': 'PO number',
  'Bestillingsnummer (PO) (valgfritt)': 'PO number (optional)',
  'Kundens innkjøpsordre. Bare hvis kunden har gitt deg et nummer for bestillingen.':
    'The customer’s purchase order. Only if the customer gave you a number for the order.',
  'Vårt tilbud/ordre': 'Our quote/order',
  'Fylles inn på nye fakturaer til kunden.': 'Filled in on new invoices to this customer.',
  'Kunden krever referanse på fakturaen': 'The customer requires a reference on invoices',
  'Fakturaen kan da ikke utstedes uten «Deres referanse» eller bestillingsnummer, så den ikke blir avvist og må krediteres.':
    'The invoice then cannot be issued without “Your reference” or a PO number, so it is not rejected and does not have to be credited.',
  'Krever ref.': 'Ref. required',
  'Fakturaen kan ikke utstedes uten «Deres referanse» eller bestillingsnummer':
    'The invoice cannot be issued without “Your reference” or a PO number',
  'Kunden krever referanse. Fakturaen kan ikke utstedes uten.':
    'This customer requires a reference. The invoice cannot be issued without one.',
  'kunden krever referanse på fakturaen. Fyll inn «Deres referanse» eller «Bestillingsnummer (PO)» med det kunden har gitt deg':
    'the customer requires a reference on the invoice. Fill in “Your reference” or “PO number” with what the customer gave you',
  'kundens krav (Krever referanse)': 'customer requirement (Reference required)',
  'Skriv inn navn på kunden eller leverandøren.':
    'Enter the name of the customer or supplier.',
  'Ikke sjekket': 'Not checked',
  'Sjekk Brreg': 'Check Brreg',
  'Uten orgnr': 'No org. no.',
  'registrert konkurs': 'registered bankrupt',
  'under avvikling': 'in liquidation',
  'under tvangsavvikling': 'in compulsory liquidation',

  // --- produkter.astro & produkter.ts ---
  'Kunne ikke hente produkter.': 'Could not load products.',
  'Kunne ikke lagre produktet.': 'Could not save the product.',
  'Kunne ikke oppdatere produktet.': 'Could not update the product.',
  'Kunne ikke slette produktet.': 'Could not delete the product.',
  'Skriv en gyldig enhetspris eks. mva (for eksempel 1250,00).':
    'Enter a valid unit price excl. VAT (for example 1250.00).',
  'Skriv en gyldig kostpris eller la feltet stå tomt.':
    'Enter a valid cost price or leave the field blank.',
  'Oppdater produkt': 'Update product',
  'stk (stykk)': 'pcs (pieces)',
  'mnd (måned)': 'mo (month)',
  'km (kilometer)': 'km (kilometre)',
  'm (meter)': 'm (metre)',
  'm2 (kvadratmeter)': 'm² (square metre)',

  // --- innkommende.astro & mottak.ts ---
  'Bokført i regnskapet.': 'Posted to the accounts.',
  'Fikk ikke bokført e-fakturaen.': 'Could not post the e-invoice.',
  'Fikk ikke bokført e-postfakturaen.': 'Could not post the email invoice.',
  'Fikk ikke lastet mottatte fakturaer. Prøv igjen.':
    'Could not load received invoices. Please try again.',
  'Fikk ikke åpnet e-fakturaen på nytt.': 'Could not reopen the e-invoice.',
  'Fikk ikke åpnet e-postfakturaen på nytt.': 'Could not reopen the email invoice.',
  'Forslaget er fylt ut fra vedlegget. Kontroller beløp, dato og mva-kode før bokføring.':
    'The suggestion has been filled from the attachment. Review amount, date, and VAT code before posting.',
  'Ikke aktivert ennå': 'Not activated yet',
  'Ingen flere ubehandlede': 'No more unprocessed',
  'Ingen leverandør valgt': 'No supplier selected',
  'Leser vedlegget med KI (Løynd) …': 'Reading attachment with AI (Løynd) …',
  'Mottak av e-faktura er ikke slått på ennå.': 'E-invoice receipt is not turned on yet.',
  'Mottak av e-faktura er slått av (kun sending er aktivert).':
    'E-invoice receipt is turned off (sending only is active).',
  'Mottak av e-faktura (EHF) er aktivt. Administrer under E-fakturainnstillinger.':
    'E-invoice (EHF) receipt is active. Manage under E-invoice settings.',
  'Mottak av e-faktura er ikke satt opp i denne installasjonen av Myntos.':
    'E-invoice receipt is not configured in this Myntos installation.',
  'Mottatt på': 'Received at',
  'Oppgi både dato og beløp før du bokfører.': 'Enter both date and amount before posting.',
  'Sending av e-faktura er på, mottak er av.': 'E-invoice sending is on; receipt is off.',
  'Sendt av (From)': 'Sent by (From)',
  'Utgifter og kjøp': 'Expenses and purchases',
  'Velg leverandør og oppgi fakturanummer for å bokføre som ubetalt leverandørfaktura.':
    'Select a supplier and enter an invoice number to post as an unpaid supplier invoice.',
  'Det er ingen flere ubehandlede fakturaer i denne visningen.':
    'There are no more unprocessed invoices in this view.',
  'Kun godkjente': 'Approved only',
  'Kun sending': 'Sending only',
  'Nye e-poster avvises': 'New emails rejected',
  'Send PDF eller bilde hit': 'Send PDF or image here',
  'Alle med avsendervarsel': 'Anyone with sender warning',
  'Egen bruker': 'Own user',
  'Godkjent avsender': 'Approved sender',
  'Ukjent avsender': 'Unknown sender',
  'Svak feil': 'Soft fail',

  // --- leverandorfaktura.astro & leverandorfaktura.ts ---
  'Alle leverandører': 'All suppliers',
  'Begrunnelsen må være minst 5 tegn.': 'The reason must be at least 5 characters.',
  'Beløp (inkl. mva)': 'Amount (incl. VAT)',
  'Betalt beløp i NOK (fra bank)': 'Amount paid in NOK (from bank)',
  'Bilaget bokføres uten mva i journal BILAG og kan reverseres som vanlig bilag ved behov.':
    'The voucher is posted without VAT in the BILAG journal and can be reversed like a regular voucher if needed.',
  'Bokfør avregning': 'Post offset',
  'Bokfør betaling': 'Post payment',
  'Det føres et motbilag i samme periode, og opprinnelig bilag blir liggende i regnskapet.':
    'A reversing voucher is posted in the same period, and the original voucher remains in the accounts.',
  'Forskuddet er avregnet mot leverandørfakturaen.':
    'The prepayment has been offset against the supplier invoice.',
  'Hver linje må ha både kostnadskategori og beløp.':
    'Each line must have both an expense category and an amount.',
  'Ingen leverandører ennå': 'No suppliers yet',
  'Ingen urealisert kursdifferanse å bokføre per valgt dato.':
    'No unrealised currency difference to post as of the selected date.',
  'Ingen åpne fakturaer fra samme leverandør': 'No open invoices from the same supplier',
  'Kunne ikke hente valutakurs fra Norges Bank. Du kan oppgi kursen manuelt.':
    'Could not fetch exchange rate from Norges Bank. You can enter the rate manually.',
  'Leverandørfaktura (samme leverandør)': 'Supplier invoice (same supplier)',
  'Merknader før bokføring': 'Notes before posting',
  'Oppgi både betalingsdato og beløp.': 'Enter both payment date and amount.',
  'Registrer leverandørkreditnota': 'Record supplier credit note',
  'Skriv inn navnet på leverandøren.': 'Enter the supplier name.',
  'Velg en balansedato før du forhåndsviser valutavurderingen.':
    'Select a balance sheet date before previewing the currency revaluation.',
  'Velg en leverandør før du registrerer fakturaen.':
    'Select a supplier before recording the invoice.',
  'Velg faktura og oppgi både dato og beløp.': 'Select an invoice and enter both date and amount.',
  'Velg leverandør': 'Select supplier',
  'Velg leverandør og oppgi både betalingsdato og beløp.':
    'Select a supplier and enter both payment date and amount.',
  'Vi fikk ikke bokført valutavurderingen.': 'Could not post the currency revaluation.',
  'Vi fikk ikke hentet leverandørfakturaene.': 'Could not load the supplier invoices.',
  'Vi fikk ikke opprettet leverandøren.': 'Could not create the supplier.',
  'Vi fikk ikke registrert leverandørfakturaen.': 'Could not record the supplier invoice.',
  'Vi fikk ikke reversert leverandørfakturaen.': 'Could not reverse the supplier invoice.',
  'Vi fikk ikke sendt leverandørfakturaen til attestering.':
    'Could not submit the supplier invoice for approval.',
  'Delvis avregnet': 'Partially offset',
  'Kundefordring (1500)': 'Accounts receivable (1500)',
  'Leverandørgjeld (2400)': 'Accounts payable (2400)',
  'Valgfri linjetekst': 'Optional line description',

  // --- attestering.astro & attestering.ts ---
  'Attesteringsforespørselen er trukket tilbake.': 'The approval request has been withdrawn.',
  'Begrunnelse (påkrevd)': 'Reason (required)',
  'Bekreft avvisning': 'Confirm rejection',
  'Bekreft godkjenning': 'Confirm approval',
  'Direkte forespørsel (ingen regel)': 'Direct request (no rule)',
  'Du må skrive en begrunnelse når du avviser en attestering.':
    'You must provide a reason when rejecting an approval.',
  'Forespørselen er avvist.': 'The request has been rejected.',
  'Ingen bestemt (styres av påkrevd rolle)': 'None specific (governed by required role)',
  'Ingen reiseregninger eller utlegg som mangler attestering':
    'No travel expenses or reimbursements awaiting approval',
  'Ingen ubetalte leverandørfakturaer som mangler attestering':
    'No unpaid supplier invoices awaiting approval',
  'Prioritet må være et heltall fra 0 og oppover.':
    'Priority must be an integer from 0 upwards.',
  'Skriv hvorfor dokumentet avvises': 'Explain why the document is being rejected',
  'Skriv inn et navn på regelen.': 'Enter a name for the rule.',
  'Trekke tilbake denne attesteringsforespørselen?': 'Withdraw this approval request?',
  'Velg et dokument å sende til attestering.': 'Select a document to submit for approval.',
  'Vi fikk ikke avvist forespørselen.': 'Could not reject the request.',
  'Vi fikk ikke hentet attesteringsforespørslene.': 'Could not load the approval requests.',
  'Vi fikk ikke trukket tilbake forespørselen.': 'Could not withdraw the request.',
  'Åpne leverandørfaktura →': 'Open supplier invoice →',
  'Åpne reiseregning →': 'Open travel expense →',
  'Oppdater regel': 'Update rule',
  'Valgfri kommentar til godkjenningen': 'Optional comment for approval',
  'Beløpet må være et positivt tall med høyst to desimaler (for eksempel 10000,00).':
    'The amount must be a positive number with at most two decimals (for example 10000.00).',

  // --- autopost.astro & autopost.ts ---
  'Fikk ikke hentet forhåndsvisning.': 'Could not load preview.',
  'Fikk ikke hentet selskapene. Last siden på nytt.':
    'Could not load companies. Reload the page.',
  'Fikk ikke kjørt automatisk bokføring akkurat nå.':
    'Could not run automatic posting right now.',
  'Fikk ikke lagret leverandørregelen.': 'Could not save the supplier rule.',
  'Fikk ikke lastet automatisk bokføring. Prøv igjen om litt.':
    'Could not load automatic posting. Please try again shortly.',
  'Innstillingene for automatisk bokføring er lagret.':
    'Automatic posting settings have been saved.',
  'Kjører …': 'Running …',
  'Klar til bokføring': 'Ready to post',
  'Holdes tilbake': 'Held back',
  'Leverandørregelen er oppdatert.': 'The supplier rule has been updated.',
  'Leverandørregelen er opprettet.': 'The supplier rule has been created.',
  'Minste sikkerhetsgrad må være mellom 50 og 100 %.':
    'Minimum confidence must be between 50% and 100%.',
  'Oppgi et gyldig maksbeløp i NOK større enn 0.':
    'Enter a valid maximum amount in NOK greater than 0.',
  'Opprett eller velg et selskap før du åpner automatisk bokføring.':
    'Create or select a company before opening automatic posting.',
  'Åpne bilag →': 'Open voucher →',
  'Ikke kontert': 'Not coded',
  Leverandørregel: 'Supplier rule',
  'Regel + KI': 'Rule + AI',
  'Uten kriterium': 'No criterion',
  'Maksbeløp på regelen må være større enn 0 kr.':
    'The rule maximum amount must be greater than 0 NOK.',
  'Oppgi minst organisasjonsnummer, del av leverandørnavn eller nøkkelord på EHF-linje.':
    'Enter at least an organisation number, part of a supplier name, or an EHF line keyword.',
  'Organisasjonsnummer må bestå av nøyaktig 9 sifre.':
    'Organisation number must consist of exactly 9 digits.',
  'Prioritet må være et heltall mellom 1 og 10 000.':
    'Priority must be an integer between 1 and 10,000.',
  'Velg eller skriv inn en gyldig kostnadskonto (f.eks. 6810).':
    'Select or enter a valid expense account (e.g. 6810).',
  'Velg en mva-kode for kjøp.': 'Select a purchase VAT code.',
  'Standard fakturaspråk': 'Default invoice language',
  'Privatperson uten organisasjonsnummer kan ikke kreve inn merverdiavgift. Alle fakturalinjer settes til 0 % mva.':
    'Private individuals without an organisation number cannot charge VAT. All invoice lines are set to 0% VAT.',
  'Du har ikke lagt inn noe kontonummer ennå, så ingen faktura kan utstedes. Den ville sagt hva kunden skylder, men ikke hvor det skal betales.':
    'You have not added a bank account yet, so no invoice can be issued. It would state what the customer owes, but not where to pay.',
  '10 timer rådgivning i mars til 1 500 kroner timen, og to kursmapper à 450':
    '10 hours consulting in March at 1,500 NOK per hour, plus two course binders at 450 each',
  'Kort følgebrev til kunden': 'Short cover note to the customer',
  'Kort forklaring som tas med på fakturalinjen':
    'Short description included on the invoice line',
  'Kort introduksjon som vises over varelinjene på PDF-en':
    'Short introduction shown above the line items on the PDF',
  'F.eks. betalingsbetingelser, leveringstid eller forbehold':
    'E.g. payment terms, delivery time, or conditions',
  'Eventuell melding til avsender': 'Optional message to sender',

  // --- Dynamic UI strings across invoicing, sales, purchasing & approval pages ---
  'Alle avdelinger og prosjekter': 'All departments and projects',
  'Blokkerer betaling': 'Blocks payment',
  'Kommentar (valgfritt)': 'Comment (optional)',
  'Vi fikk ikke hentet attesteringsreglene.': 'Could not load the approval rules.',
  'Vi fikk ikke lastet siden.': 'Could not load the page.',
  Deaktivert: 'Disabled',
  'Fikk ikke oppdatert regelen.': 'Could not update the rule.',
  'Fikk ikke slettet regelen.': 'Could not delete the rule.',
  Linje: 'Line',
  'Linjene er kopiert. Kontroller beskrivelse, antall og pris, og at leveringsdatoen gjelder denne leveransen.':
    'Lines copied. Check description, quantity, and price, and confirm the delivery date applies to this delivery.',
  'Vi fikk ikke laget linjer av beskrivelsen.': 'Could not generate lines from the description.',
  'Lim inn e-posten fra kunden, eller skriv noen ord om salget.':
    'Paste the email from the customer, or write a few words about the sale.',
  'Bekreft kjøper fra Enhetsregisteret': 'Confirm buyer from Enhetsregisteret',
  'Ja, fortsett': 'Yes, continue',
  'Det var ingenting i teksten å fylle inn.': 'There was nothing in the text to fill in.',
  'Kjøperen sto allerede i skjemaet, så den er ikke endret.':
    'The buyer was already entered in the form, so it was not changed.',
  'Identifisert med': 'Identified by',
  'ingenting, og § 5-1-2 krever adresse eller organisasjonsnummer':
    'nothing, and § 5-1-2 requires an address or organisation number',
  'ingen konto lagt inn, legg den inn under Organisasjon → Selskapet':
    'no account entered, add it under Organisation → Company',
  'settes ved utstedelse': 'assigned when issued',
  'hentes automatisk fra Norges Bank ved utstedelse':
    'fetched automatically from Norges Bank when issued',
  'Innbetalingen er reversert.': 'The payment has been reversed.',
  'Marker som ubetalt': 'Mark as unpaid',
  'Vi fikk ikke markert fakturaen som ubetalt.': 'Could not mark the invoice as unpaid.',
  'omført fra tidligere faktura': 'transferred from prior invoice',
  'Allerede utbetalt': 'Already refunded',
  'Utbetalingen er reversert.': 'The refund has been reversed.',
  'Dager over forfall': 'Days overdue',
  'Maks purregebyr i dag': 'Maximum reminder fee today',
  'Purregebyr (0 % mva)': 'Reminder fee (0% VAT)',
  'Forsinkelsesrente (0 % mva)': 'Late payment interest (0% VAT)',
  'Oppretter purring og arkiverer PDF …': 'Creating reminder and archiving PDF …',
  'Allerede kreditert': 'Already credited',
  'E-faktura er ikke satt opp i denne installasjonen av Myntos.':
    'E-invoicing is not configured in this Myntos installation.',
  'Innkommende faktura · EHF': 'Incoming invoice · EHF',
  'Innkommende kreditnota · EHF': 'Incoming credit note · EHF',
  'Innkommende faktura': 'Incoming invoice',
  'Innkommende kreditnota': 'Incoming credit note',
  'Bokført i regnskapet. Ført som leverandørfaktura på konto 2400.':
    'Posted to the ledger. Recorded as supplier invoice on account 2400.',
  'Fikk ikke hentet e-fakturaen.': 'Could not load the e-invoice.',
  'Fikk ikke hentet e-postfakturaen.': 'Could not load the email invoice.',
  'Fikk ikke lagret godkjent avsender.': 'Could not save approved sender.',
  '1 ubehandlet faktura i Innboks': '1 unprocessed invoice in Inbox',
  'Registrer kreditnota': 'Record credit note',
  'Legg ved bilag': 'Attach voucher',
  'Reverser avregning': 'Reverse offset',
  'Avregn mot faktura': 'Offset against invoice',
  'Reverser forskudd': 'Reverse prepayment',
  '25 % (alminnelig sats)': '25% (standard rate)',
  'Klare for inkasso': 'Ready for debt collection',
  Klar: 'Ready',
  'Ikke klar': 'Not ready',
  'Ikke konfigurert': 'Not configured',
  'Vi fikk ikke lastet utsendelse og purreplan.':
    'Could not load dispatch and reminder schedule.',
  'Registerkontrollen feilet.': 'Registry check failed.',
  'Vi fikk ikke sjekket organisasjonsnummeret.': 'Could not check the organisation number.',
  'Vi fikk ikke hentet listen.': 'Could not load the list.',
  'Dokumentrabatt eks. mva (kr)': 'Document discount excl. VAT (NOK)',
  'Vi fikk ikke vist PDF-en her. Bruk «Last ned PDF» i stedet.':
    'Could not display the PDF here. Use "Download PDF" instead.',
  'Marker sendt': 'Mark sent',
  'Gjenåpne som utkast': 'Reopen as draft',
  'Gyldig til': 'Valid until',
  'Ikke oppgitt': 'Not specified',
  Bekreftet: 'Confirmed',
  'Takk! Aksepten er registrert hos avsender.':
    'Thank you! Your acceptance has been recorded with the sender.',
  'Svaret ditt om avslag er registrert hos avsender.':
    'Your decline response has been recorded with the sender.',
  'QR-kode for tofaktorautentisering': 'QR code for two-factor authentication',
  'Intet valgt selskap': 'No company selected',
  'Endre forfallsdato': 'Change due date',
  'Endrer bare forfallsdatoen. Bokført bilag og sendt EHF berøres ikke.':
    'Changes only the due date. The posted voucher and sent EHF are untouched.',
  'Velg en ny forfallsdato.': 'Choose a new due date.',
  'Vi fikk ikke oppdatert forfallsdatoen.': 'Could not update the due date.',
  'Betal i banken (PSD2)': 'Pay via bank (PSD2)',
  'Betal valgte i banken (PSD2)': 'Pay selected via bank (PSD2)',
  'Godkjenn og betal nå': 'Approve and pay now',
  'Oppgi dato, beløp og beskrivelse før du godkjenner og betaler.':
    'Enter date, amount, and description before approving and paying.',
  'Leverandørfakturaen er allerede betalt.': 'This supplier invoice is already paid.',
  'Fikk ikke hentet leverandørfakturaen.': 'Could not load the supplier invoice.',
  'Fakturaen ble bokført som leverandørfaktura, men betalingsvinduet kunne ikke åpnes automatisk. Trykk «Betal i banken (PSD2)» over.':
    'The invoice was booked as a supplier invoice, but the payment dialog could not be opened automatically. Press "Pay via bank (PSD2)" above.',
  'Fjern valg': 'Clear selection',
  'Filtrer mottatte dokumenter': 'Filter received documents',
  'Leverandør, fakturanr., emne eller fil …': 'Supplier, invoice no., subject, or file …',
  'Filtrer leverandørfakturaer': 'Filter supplier invoices',
  'Fakturanr., leverandør, KID eller tekst …': 'Invoice no., supplier, KID, or text …',
  'Søk på navn, orgnr eller nr.': 'Search by name, org. no., or no.',
  'Søk i kunder og leverandører': 'Search customers and suppliers',
  'Filtrer på type': 'Filter by type',

  // --- Dynamic script labels across /autopost/, /massefakturering/, /parter/, /tilbud/, /vis-dokument/ ---
  'Fikk ikke lagret innstillingene.': 'Could not save the settings.',
  'Legg inn minst en fakturalinje med beskrivelse og pris.':
    'Add at least one invoice line with a description and price.',
  'Purreplanen er lagret.': 'The reminder schedule has been saved.',
  'Kunne ikke trekke tilbake kundelenken.': 'Could not revoke the customer link.',
  'Kundelenken er opprettet.': 'The customer link has been created.',
  'Lenken er kopiert til utklippstavlen.': 'The link has been copied to the clipboard.',
  'Kunne ikke kopiere automatisk. Kopier lenken manuelt.':
    'Could not copy automatically. Copy the link manually.',
  'Oppgi mottakerens e-postadresse.': "Enter the recipient's email address.",
  'Endringen feilet.': 'The update failed.',
  'Dokumentrabatt (%)': 'Document discount (%)',
  'Lag ordrebekreftelse': 'Create order confirmation',
  'Dokumentnr.': 'Document no.',
  t: 'h',
  mnd: 'mo',
  'Design på e-post og faktura': 'Email and invoice design',
  'Velg design på e-post og faktura': 'Choose email and invoice design',
  'Svaradresse mangler. Kundene kan ikke svare direkte på e-posten før du legger inn selskapets e-postadresse.':
    'Reply-to address is missing. Customers cannot reply directly to this email until you add your company email address.',
  'Selskapets svaradresse': 'Company reply-to address',
  'Lagre svaradresse': 'Save reply-to address',
  'Be en administrator eller eier legge inn e-postadresse under Selskapsinnstillinger.':
    'Ask an administrator or owner to add an email address under Company settings.',
  'Forhåndsvisning av e-post': 'Email preview',
  'Svaradresse (Svar til) mangler for selskapet': 'Reply-to address is missing for the company',
  'Uten selskaps-e-post kan ikke kundene svare direkte på faktura-e-posten, og e-posten merkes med at den ikke kan besvares.':
    'Without a company email address, customers cannot reply directly to the invoice email, and the email is marked as no-reply.',
  'Blindkopi til egen e-post': 'Blind copy to your own email',
  'Bruk selskapets e-post': 'Use company email',
  'f.eks. regnskap@firma.no': 'e.g. accounting@company.com',
  'Send en skjult kopi (BCC) til din egen innboks ved hver e-postutsending, slik at du ser e-posten kunden får.':
    'Send a hidden copy (BCC) to your own inbox on every email dispatch so you see the email your customer receives.',
  Blindkopi: 'Blind copy (BCC)',
  'Klargjør siden …': 'Preparing page …',
  'Fullfør oppsettet før du bruker faste fakturaer': 'Complete setup before using recurring invoices',
  'Før du oppretter og sender faste fakturaer må selskapet ha bankkonto, svaradresse (Svar til) og standard utsendingsvalg på plass under Innstillinger.':
    'Before creating and sending recurring invoices, the company must have a bank account, reply-to email, and default delivery settings configured under Settings.',
  'KI-utkastet ditt venter og åpnes automatisk så snart oppsettet er lagret.':
    'Your AI draft is waiting and will open automatically once setup is saved.',
  'Gå til oppsett under Innstillinger →': 'Go to setup under Settings →',
  'Be en eier eller administrator fullføre oppsettet under Faktura → Innstillinger.':
    'Ask an owner or administrator to complete setup under Invoices → Settings.',
  'Svaradresse (Svar til) mangler for selskapet.': 'Reply-to address is missing for the company.',
  'Legg inn under Innstillinger →': 'Add under Settings →',
  'Endre i Innstillinger': 'Change in Settings',
  'Overstyr blindkopi (BCC) for denne malen': 'Override blind copy (BCC) for this template',
  'La stå tomt for å bruke standard fra Innstillinger':
    'Leave blank to use the default from Settings',
  'Vanlige fakturaer': 'Standard invoices',
  'Fakturanummerering, KID, firmalogo og standard PDF-utseende for utgående fakturaer.':
    'Invoice numbering, KID, company logo, and default PDF style for outgoing invoices.',
  'Allerede utstedte dokumenter endres ikke, og løpenummeret kan bare flyttes fremover (bokføringsforskriften § 5-1-3).':
    'Already issued documents are not changed, and the sequence number can only move forward (Bookkeeping Regulation § 5-1-3).',
  'Vises på fakturaer, tilbud, purringer og i selskapsvelgeren.':
    'Shown on invoices, quotes, reminders, and in the company switcher.',
  'Samme innstilling ligger under': 'The same setting is available under',
  'Selskapet → Tilpasning': 'The company → Customisation',
  'Oppsett, svaradresse, blindkopi og e-postutseende for faste fakturaer og abonnement.':
    'Setup, reply-to email, blind copy, and email style for recurring invoices and subscriptions.',
  'Oppsett for faste fakturaer': 'Recurring invoice setup',
  'Svaradresse, standard blindkopi (BCC) og leveringsmåte for automatiske utsendelser.':
    'Reply-to email, default blind copy (BCC), and delivery method for automatic dispatches.',
  'Brukes for alle automatiske fakturautsendelser og abonnement. Når oppsettet er lagret kan du opprette og sende faste fakturaer under fanen Faste fakturaer.':
    'Used for all automatic invoice dispatches and subscriptions. Once saved, you can create and send recurring invoices under the Recurring invoices tab.',
  'Ikke satt opp': 'Not set up',
  'Selskapet må ha minst en bankkonto registrert før du kan aktivere faste fakturaer.':
    'The company must have at least one registered bank account before you can enable recurring invoices.',
  'Bare eiere og administratorer kan endre selskapsinnstillinger for faste fakturaer.':
    'Only owners and administrators can change company settings for recurring invoices.',
  'Svaradresse (Svar til)': 'Reply-to email (Reply-To)',
  'Kundene svarer til denne adressen når faktura sendes på e-post fra Myntos.':
    'Customers reply to this address when invoices are emailed from Myntos.',
  'Standard blindkopi (BCC)': 'Default blind copy (BCC)',
  'Bruk svaradressen': 'Use reply-to address',
  'Send en skjult kopi til egen innboks ved hver e-postutsending. Kan overstyres per mal.':
    'Send a hidden copy to your own inbox on every email dispatch. Can be overridden per template.',
  'Standard leveringsmåte': 'Default delivery method',
  'Forhåndsvelges når du oppretter en ny fast faktura med automatisk utsending.':
    'Pre-selected when you create a new recurring invoice with automatic sending.',
  'Lagre og aktiver faste fakturaer': 'Save and enable recurring invoices',
  'Gå til Faste fakturaer →': 'Go to Recurring invoices →',
  Forhåndsbetalt: 'Prepaid',
  Fakturabeløp: 'Invoice amount',
  'Kundetype for kunder uten org.nr.': 'Customer type for customers without org. no.',
  'Bruk kundens innstilling (standard: bedrift)': 'Use customer setting (default: business)',
  'Privatperson / forbruker': 'Private consumer',
  'Bedrift / næringsdrivende': 'Business customer',
  'Kunder med org.nr. faktureres alltid som bedrift. Velg «Privatperson» for foreningsmedlemmer, leietakere og forbrukere uten org.nr.':
    'Customers with an org. no. are always invoiced as businesses. Select "Private consumer" for club members, tenants, and consumers without an org. no.',
  Kundetype: 'Customer type',
  '(for kunder uten org.nr.)': '(for customers without org. no.)',
  'Ikke angitt (standard: bedrift)': 'Not specified (default: business)',
  'Kunder med norsk org.nr. regnes alltid som bedrifter. Velg «Privatperson» for medlemmer, leietakere og forbrukere uten org.nr.':
    'Customers with a Norwegian org. no. are always treated as businesses. Select "Private consumer" for members, tenants, and consumers without an org. no.',
  'Allerede betalt (bank, kort eller kontant)': 'Already paid (bank, card, or cash)',
  'Betalt privat (eier eller ansatt)': 'Paid privately (owner or employee)',
  'Kredittkort (2385)': 'Credit card (2385)',
  'Betalt privat av': 'Paid privately by',
  Eier: 'Owner',
  Ansatt: 'Employee',
  'Navn (valgfritt)': 'Name (optional)',
  'F.eks. Ola Nordmann': 'E.g. Ola Nordmann',
};

const PATTERNS: readonly PatternRule[] = [
  // --- Document titles ---
  {
    pattern: /^(Faktura|Kreditnota|Tilbud|Ordrebekreftelse) (.+) \| Myntos$/,
    replace: (_m, kind, num) => `${translateDocKind(kind)} ${num} | Myntos`,
  },

  // --- /attestering/ dynamic patterns ---
  {
    pattern: /^(.+?) · nr\. (.+?) · (.+?) \(forfall (.+?)\)$/,
    replace: (_m, name, num, amt, due) =>
      `${name} · no. ${num} · ${amt} (due ${translateDateSegment(due)})`,
  },
  {
    pattern:
      /^(?:(?:(?:Forfall |Innsender |Regel: |Godkjenner: |Krav: )[^·]+|Direkte forespørsel \(ingen regel\)) · )+Sendt [^·]+$/,
    replace: (full) =>
      full
        .split(' · ')
        .map((part) => {
          if (part.startsWith('Forfall ')) return `Due ${translateDateSegment(part.slice(8))}`;
          if (part.startsWith('Innsender ')) return `Submitted by ${part.slice(10)}`;
          if (part.startsWith('Regel: ')) return `Rule: ${part.slice(7)}`;
          if (part === 'Direkte forespørsel (ingen regel)') return 'Direct request (no rule)';
          if (part.startsWith('Godkjenner: ')) return `Approver: ${part.slice(12)}`;
          if (part.startsWith('Krav: ')) return `Required: ${translateRoleLabel(part.slice(6))}`;
          const sentBy = /^Sendt (.+?) av (.+)$/.exec(part);
          if (sentBy) return `Submitted ${translateDateSegment(sentBy[1])} by ${sentBy[2]}`;
          if (part.startsWith('Sendt ')) return `Submitted ${translateDateSegment(part.slice(6))}`;
          return part;
        })
        .join(' · '),
  },
  {
    pattern: /^(Alle dokumenter|Leverandørfaktura|Reiseregning \/ utlegg) · (.+)$/,
    replace: (_m, kind, rest) => {
      const trRest = rest
        .split(' · ')
        .map((part) => {
          const range = /^(.+?) til (.+)$/.exec(part);
          if (range) return `${range[1]} to ${range[2]}`;
          if (part.startsWith('Fra ')) return `From ${part.slice(4)}`;
          if (part.startsWith('Inntil ')) return `Up to ${part.slice(7)}`;
          if (part.startsWith('Leverandør: ')) return `Supplier: ${part.slice(12)}`;
          return part;
        })
        .join(' · ');
      return `${translateAttesteringDocKind(kind)} · ${trRest}`;
    },
  },
  {
    pattern: /^(\d+) (?:klar|klare) for deg$/,
    replace: '$1 ready for you',
  },
  {
    pattern: /^(\d+) av (\d+) godkjenninger$/,
    replace: '$1 of $2 approvals',
  },
  {
    pattern: /^Regel: (.+)$/,
    replace: 'Rule: $1',
  },
  {
    pattern: /^Godkjenner: (.+)$/,
    replace: 'Approver: $1',
  },
  {
    pattern: /^Krav: (.+)$/,
    replace: (_m, role) => `Required: ${translateRoleLabel(role)}`,
  },
  {
    pattern: /^Innsender (.+)$/,
    replace: 'Submitted by $1',
  },
  {
    pattern: /^Merknad: (.+)$/,
    replace: 'Note: $1',
  },
  {
    pattern: /^Sendt (.+?) av (.+)$/,
    replace: (_m, ts, who) => `Submitted ${translateDateSegment(ts)} by ${who}`,
  },
  {
    pattern: /^Sendt (.+)$/,
    replace: (_m, ts) => `Submitted ${translateDateSegment(ts)}`,
  },
  {
    pattern: /^Trinn (\d+): (Godkjent|Avvist) av (.+?) \((.+?)\)(?:: «(.+)»)?$/,
    replace: (_m, step, action, who, ts, comment) => {
      const act = action === 'Godkjent' ? 'Approved' : 'Rejected';
      const base = `Step ${step}: ${act} by ${who} (${translateDateSegment(ts)})`;
      return comment ? `${base}: "${comment}"` : base;
    },
  },
  {
    pattern: /^Rediger regel: (.+)$/,
    replace: 'Edit rule: $1',
  },
  {
    pattern: /^Prioritet (\d+)$/,
    replace: 'Priority $1',
  },
  {
    pattern: /^Bestemt godkjenner: (.+?) \(rollekrav: (.+?)\)$/,
    replace: (_m, name, role) => `Specific approver: ${name} (role required: ${translateRoleLabel(role)})`,
  },
  {
    pattern: /^Godkjennes av: (.+)$/,
    replace: (_m, role) => `Approved by: ${translateRoleLabel(role)}`,
  },
  {
    pattern: /^Slette attesteringsregelen «(.+)»\?$/,
    replace: 'Delete approval rule "$1"?',
  },
  {
    pattern: /^Attestering: (\d+) av (\d+) godkjenninger$/,
    replace: 'Approval: $1 of $2 approvals',
  },
  {
    pattern: /^Attestering: (.+)$/,
    replace: (_m, st) => `Approval: ${translateApprovalStatus(st)}`,
  },
  {
    pattern: /^Leverandør: (.+)$/,
    replace: 'Supplier: $1',
  },

  // --- /autopost/ dynamic patterns ---
  {
    pattern: /^Klar til bokføring: (\d+)$/,
    replace: 'Ready to post: $1',
  },
  {
    pattern: /^Holdes tilbake: (\d+)$/,
    replace: 'Held back: $1',
  },
  {
    pattern: /^Kjøring fullført: (\d+) bokført, (\d+) holdt tilbake, (\d+) feilet\.$/,
    replace: 'Run completed: $1 posted, $2 held back, $3 failed.',
  },
  {
    pattern: /^Rediger regel #(\d+)$/,
    replace: 'Edit rule #$1',
  },
  {
    pattern: /^Slette leverandørregel #(\d+)\?$/,
    replace: 'Delete supplier rule #$1?',
  },
  {
    pattern: /^EHF-linje inneholder «(.+)»$/,
    replace: 'EHF line contains "$1"',
  },
  {
    pattern: /^Navn inneholder «(.+)»$/,
    replace: 'Name contains "$1"',
  },
  {
    pattern: /^Orgnr (.+)$/,
    replace: 'Org. no. $1',
  },
  {
    pattern: /^orgnr (.+)$/,
    replace: 'org. no. $1',
  },
  {
    pattern: /^Dokument #(\d+)$/,
    replace: 'Document #$1',
  },
  {
    pattern: /^Dimensjon #(\d+)$/,
    replace: 'Dimension #$1',
  },
  {
    pattern: /^Konto (\S+) · mva (\S+)$/,
    replace: 'Account $1 · VAT $2',
  },
  {
    pattern: /^(.+?) · mva (\S+)$/,
    replace: '$1 · VAT $2',
  },
  {
    pattern: /^mva (\S+)$/,
    replace: 'VAT $1',
  },
  {
    pattern: /^Konto (\S+)$/,
    replace: 'Account $1',
  },
  {
    pattern: /^([A-Z]{3}) \(manuell\)$/,
    replace: '$1 (manual)',
  },

  // --- /leverandorfaktura/ dynamic patterns ---
  {
    pattern: /^(\d+) (?:åpen faktura|åpne fakturaer)$/,
    replace: (_m, n) => `${n} open ${n === '1' ? 'invoice' : 'invoices'}`,
  },
  {
    pattern: /^(\d+) (?:forfalt faktura|forfalte fakturaer)$/,
    replace: (_m, n) => `${n} overdue ${n === '1' ? 'invoice' : 'invoices'}`,
  },
  {
    pattern: /^(\d+) (?:åpent forskudd|åpne forskudd)$/,
    replace: (_m, n) => `${n} open ${n === '1' ? 'prepayment' : 'prepayments'}`,
  },
  {
    pattern: /^Beløp i ([A-Z]{3})$/,
    replace: 'Amount in $1',
  },
  {
    pattern: /^Oppgi brutto beløp i ([A-Z]{3}) på hver linje\. Myntos regner om til NOK med valgt kurs og bokfører bilaget i NOK med valutainformasjon for SAF-T\.$/,
    replace:
      'Enter the gross amount in $1 on each line. Myntos converts to NOK at the selected rate and posts the voucher in NOK with currency details for SAF-T.',
  },
  {
    pattern: /^Fakturadato (.+)$/,
    replace: (_m, d) => `Invoice date ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Forfall (.+)$/,
    replace: (_m, d) => `Due ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Kursdato (.+)$/,
    replace: (_m, d) => `Rate date ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Bilag (.+)$/,
    replace: 'Voucher $1',
  },
  {
    pattern: /^Fakturabeløp (.+)$/,
    replace: 'Invoice amount $1',
  },
  {
    pattern: /^Åpent i NOK (.+)$/,
    replace: 'Open in NOK $1',
  },
  {
    pattern: /^Gjenstår (.+)$/,
    replace: 'Remaining $1',
  },
  {
    pattern: /^(Betalt|Tilbakebetalt) (.+?): (.+?) \(bilag (.+?), konto (.+?)\)$/,
    replace: (_m, verb, dt, amtPart, vno, acc) => {
      const enVerb = verb === 'Tilbakebetalt' ? 'Refunded' : 'Paid';
      const enAmt = amtPart
        .replace(/, betalt (.+?)(?=, |$)/, ', paid $1')
        .replace(/, valutagevinst (.+?) på 8060/, ', FX gain $1 on 8060')
        .replace(/, valutatap (.+?) på 8160/, ', FX loss $1 on 8160');
      return `${enVerb} ${translateDateSegment(dt)}: ${enAmt} (voucher ${vno}, account ${acc})`;
    },
  },
  {
    pattern: /^Betalt (.+)$/,
    replace: (_m, rest) => `Paid ${translateDateSegment(rest)}`,
  },
  {
    pattern: /^Bokført (.+?)\. Ført som leverandørfaktura på konto 2400\.$/,
    replace: (_m, d) =>
      `Posted ${translateDateSegment(d)}. Recorded as supplier invoice on account 2400.`,
  },
  {
    pattern: /^Bokført (.+)$/,
    replace: (_m, rest) => `Posted ${translateDateSegment(rest)}`,
  },
  {
    pattern:
      /^Avregnet (.+?) mot faktura nr\. (.+?): (.+?) \(bilag (.+?)\)(?: \(reversert, bilag (.+?)\))?$/,
    replace: (_m, d, num, amt, vno, rev) =>
      `Offset ${translateDateSegment(d)} against invoice no. ${num}: ${amt} (voucher ${vno})${rev ? ` (reversed, voucher ${rev})` : ''}`,
  },
  {
    pattern: /^Avregnet (.+) mot faktura nr\. (.+):$/,
    replace: (_m, d, num) => `Offset ${translateDateSegment(d)} against invoice no. ${num}:`,
  },
  {
    pattern: /^Avregnet (.+)$/,
    replace: 'Offset $1',
  },
  {
    pattern: /^Forskudd (.+)$/,
    replace: 'Prepayment $1',
  },
  {
    pattern: /^Fra konto (.+)$/,
    replace: 'From account $1',
  },
  {
    pattern: /^Reversert med bilag (.+)$/,
    replace: 'Reversed by voucher $1',
  },
  {
    pattern: /^Bokført verdi på 2400: (.+)\. La feltet stå tomt for 0,00 kr i valutadifferanse\.$/,
    replace: 'Booked value on 2400: $1. Leave blank for 0.00 NOK currency difference.',
  },
  {
    pattern: /^Valutagevinst (.+) føres kredit konto 8060 \(mva-fritt\)\.$/,
    replace: 'FX gain $1 posted credit account 8060 (VAT-free).',
  },
  {
    pattern: /^Valutatap (.+) føres debet konto 8160 \(mva-fritt\)\.$/,
    replace: 'FX loss $1 posted debit account 8160 (VAT-free).',
  },
  {
    pattern: /^Ingen valutadifferanse \(bokført verdi (.+)\)\.$/,
    replace: 'No currency difference (booked value $1).',
  },
  {
    pattern: /^La ved (.+) på leverandørfaktura (.+)\.$/,
    replace: 'Attached $1 to supplier invoice $2.',
  },
  {
    pattern: /^Leverandørfaktura nr\. (.+) er sendt til attestering\.$/,
    replace: 'Supplier invoice no. $1 has been submitted for approval.',
  },
  {
    pattern: /^Leverandørfaktura nr\. (.+) er reversert\.$/,
    replace: 'Supplier invoice no. $1 has been reversed.',
  },
  {
    pattern: /^Avregningen mot faktura nr\. (.+) er reversert\.$/,
    replace: 'Offset against invoice no. $1 has been reversed.',
  },
  {
    pattern: /^Forskuddsbetalingen til (.+) er reversert\.$/,
    replace: 'Prepayment to $1 has been reversed.',
  },
  {
    pattern: /^Registrerte (leverandørfaktura|leverandørkreditnota) nr\. (.+?)(\s*\(.+\))? \(bilag (.+)\)\.$/,
    replace: (_m, kind, num, fx, vno) =>
      `Recorded ${translateDocKind(kind)} no. ${num}${fx ?? ''} (voucher ${vno}).`,
  },
  {
    pattern: /^Registrerte forskuddsbetaling på (.+) til (.+) \(bilag (.+)\)\.$/,
    replace: 'Recorded prepayment of $1 to $2 (voucher $3).',
  },
  {
    pattern: /^Henter Norges Banks midkurs for ([A-Z]{3}) per (.+) …$/,
    replace: (_m, cur, d) => `Fetching Norges Bank mid-rate for ${cur} as of ${translateDateSegment(d)} …`,
  },
  {
    pattern:
      /^Norges Banks? midkurs per (.+?): 1 ([A-Z]{3}) = ([\d.,]+) NOK\. Du kan overstyre kursen manuelt ved behov\.$/,
    replace: (_m, d, cur, rate) =>
      `Norges Bank mid-rate as of ${translateDateSegment(d)}: 1 ${cur} = ${rate.replace(',', '.')} NOK. You can override the rate manually if needed.`,
  },
  {
    pattern: /^Norges Banks? midkurs per (.+): 1 ([A-Z]{3}) = ([\d.,]+) NOK\.$/,
    replace: (_m, d, cur, rate) =>
      `Norges Bank mid-rate as of ${translateDateSegment(d)}: 1 ${cur} = ${rate.replace(',', '.')} NOK.`,
  },
  {
    pattern: /^(.+?) · konto (\d+)$/,
    replace: '$1 · account $2',
  },
  {
    pattern: /^Sluttkurser per (.+?): (.+)$/,
    replace: (_m, d, rest) => `Closing rates as of ${translateDateSegment(d)}: ${rest}`,
  },
  {
    pattern: /^Ingen utenlandske valutaer med åpne poster per (.+)\.$/,
    replace: (_m, d) => `No foreign currencies with open items as of ${translateDateSegment(d)}.`,
  },
  {
    pattern: /^Valutavurdering bokført som bilag (.+) \((.+)\)$/,
    replace: (_m, vno, d) => `Currency revaluation posted as voucher ${vno} (${translateDateSegment(d)})`,
  },
  {
    pattern: /^Faktura nr\. (.+) \(gjenstår (.+)\)$/,
    replace: 'Invoice no. $1 (remaining $2)',
  },
  {
    pattern: /^([A-Z]{3}) · kurs (.+)$/,
    replace: '$1 · rate $2',
  },

  // --- /faktura/ dynamic patterns ---
  {
    pattern: /^Fjern linje (\d+)$/,
    replace: 'Remove line $1',
  },
  {
    pattern: /^Henter kurs for ([A-Z]{3}) fra Norges Bank …$/,
    replace: 'Fetching rate for $1 from Norges Bank …',
  },
  {
    pattern: /^Fant ikke kurs for ([A-Z]{3}) fra Norges Bank\. Oppgi kurs manuelt\.$/,
    replace: 'No rate found for $1 from Norges Bank. Enter the rate manually.',
  },
  {
    pattern: /^Rabatt eks\. mva \((.+)\)$/,
    replace: (_m, unit) => `Discount excl. VAT (${unit === 'kr' ? 'NOK' : unit})`,
  },
  {
    pattern: /^Kopier linjene fra faktura (.+)$/,
    replace: 'Copy lines from invoice $1',
  },
  {
    pattern: /^(\d+) (?:linje|linjer)$/,
    replace: (_m, n) => `${n} ${n === '1' ? 'line' : 'lines'}`,
  },
  {
    pattern: /^(\d+) ting må rettes først$/,
    replace: (_m, n) => `${n} ${n === '1' ? 'item' : 'items'} must be fixed first`,
  },
  {
    pattern: /^(\d+) ting er verdt å vite$/,
    replace: (_m, n) => `${n} ${n === '1' ? 'thing' : 'things'} worth knowing`,
  },
  {
    pattern: /^Organisasjonsnummer (.+)$/,
    replace: 'Organisation number $1',
  },
  {
    pattern: /^(.+) · (Sendt som EHF|Levert som EHF|EHF kom ikke fram)$/,
    replace: (_m, docPart, ehfPart) => {
      const docMap: Record<string, string> = {
        Ubetalt: 'Unpaid',
        'Delvis betalt': 'Partially paid',
        Betalt: 'Paid',
        Forfalt: 'Overdue',
        'Delvis betalt, forfalt': 'Partially paid, overdue',
        Kreditert: 'Credited',
        Tapsført: 'Written off',
        Utstedt: 'Issued',
        Utkast: 'Draft',
        Kreditnota: 'Credit note',
        'Kreditnota (utbetalt)': 'Credit note (refunded)',
        'Kreditnota (delvis utbetalt)': 'Credit note (partially refunded)',
      };
      const ehfMap: Record<string, string> = {
        'Sendt som EHF': 'Sent as EHF',
        'Levert som EHF': 'Delivered as EHF',
        'EHF kom ikke fram': 'EHF delivery failed',
      };
      const baseDoc = docPart.replace(/ \(delvis kreditert\)$/, '');
      const translatedBase = docMap[baseDoc] ?? baseDoc;
      const translatedDoc =
        baseDoc !== docPart ? `${translatedBase} (partially credited)` : translatedBase;
      return `${translatedDoc} · ${ehfMap[ehfPart] ?? ehfPart}`;
    },
  },
  {
    pattern: /^(Ubetalt|Delvis betalt|Betalt|Forfalt|Delvis betalt, forfalt|Utstedt) \(delvis kreditert\)$/,
    replace: (_m, base) => {
      const docMap: Record<string, string> = {
        Ubetalt: 'Unpaid',
        'Delvis betalt': 'Partially paid',
        Betalt: 'Paid',
        Forfalt: 'Overdue',
        'Delvis betalt, forfalt': 'Partially paid, overdue',
        Utstedt: 'Issued',
      };
      return `${docMap[base] ?? base} (partially credited)`;
    },
  },
  {
    pattern: /^Faktura (.+) er utstedt$/,
    replace: 'Invoice $1 has been issued',
  },
  {
    pattern: /^Faktura (.+) som PDF$/,
    replace: 'Invoice $1 as PDF',
  },
  {
    pattern: /^Kreditnota (.+) som PDF$/,
    replace: 'Credit note $1 as PDF',
  },
  {
    pattern: /^Fakturautkast som PDF$/,
    replace: 'Invoice draft as PDF',
  },
  {
    pattern: /^(Åpne|Lukk) (faktura|kreditnota) (.+)$/,
    replace: (_m, verb, kind, num) =>
      `${verb === 'Åpne' ? 'Open' : 'Close'} ${translateDocKind(kind)} ${num}`,
  },
  {
    pattern: /^Fakturarabatt \((.+)\)$/,
    replace: (_m, inner) => `Invoice discount (${translateDocDiscount(inner)})`,
  },
  {
    pattern: /^(.+? % fakturarabatt|.+? kr fakturarabatt \(eks\. mva\)) \(-(.+)\)$/,
    replace: (_m, disc, amt) => `${translateDocDiscount(disc)} (-${amt})`,
  },
  {
    pattern: /^(.+? kr fakturarabatt \(eks\. mva\)|.+? % fakturarabatt)$/,
    replace: (_m, disc) => translateDocDiscount(disc),
  },
  {
    pattern:
      /^(\d+) (?:linje|linjer) satt inn\. Kontroller beskrivelse, antall, pris og mva\. Det er du som utsteder fakturaen\.(?:\s+(.+))?$/,
    replace: (_m, n, tail) =>
      `${n} ${n === '1' ? 'line' : 'lines'} inserted. Check description, quantity, price, and VAT. You are the issuer of the invoice.${tail ? ` ${tail}` : ''}`,
  },
  {
    pattern: /^(Fylte inn (.+?)\.|Det var ingenting i teksten å fylle inn\.)(.*)$/,
    replace: (_m, _first, listStr, rest) => {
      let enFirst: string;
      if (listStr) {
        const ogIdx = listStr.lastIndexOf(' og ');
        if (ogIdx !== -1) {
          const head = listStr
            .slice(0, ogIdx)
            .split(', ')
            .map(translateFillPart)
            .join(', ');
          const tail = translateFillPart(listStr.slice(ogIdx + 4));
          enFirst = `Filled in ${head} and ${tail}.`;
        } else {
          enFirst = `Filled in ${translateFillPart(listStr)}.`;
        }
      } else {
        enFirst = 'There was nothing in the text to fill in.';
      }
      const enRest = rest
        .replace(
          'Kjøperen sto allerede i skjemaet, så den er ikke endret.',
          'The buyer was already entered in the form, so it was not changed.',
        )
        .replace(
          'Kontroller alt som er merket KI. Det er du som utsteder fakturaen.',
          'Check everything marked AI. You are the issuer of the invoice.',
        )
        .replace(
          'Beskriv salget under «Linjer», eller skriv linjene selv.',
          'Describe the sale under "Lines", or enter the lines yourself.',
        )
        .replace('Skriv inn linjene under «Linjer».', 'Enter the lines under "Lines".');
      return `${enFirst}${enRest}`;
    },
  },
  {
    pattern: /^settes ved utstedelse, trolig (.+)$/,
    replace: 'assigned when issued, likely $1',
  },
  {
    pattern: /^([A-Z]{3}) \(hentes automatisk fra Norges Bank ved utstedelse\)$/,
    replace: '$1 (fetched automatically from Norges Bank when issued)',
  },
  {
    pattern:
      /^(.+?) til (.+?), forfall (.+?)(?:, KID ([^.]+))?\. (Den er bokført i regnskapet\. )?(PDF-en .+|EHF-filen .+|Kunden kan ikke ta imot .+)$/,
    replace: (_m, amt, buyer, due, kid, booked, files) =>
      `${amt} to ${buyer}, due ${translateDateSegment(due)}${kid ? `, KID ${kid}` : ''}. ${booked ? 'It has been posted to the ledger. ' : ''}${translateDoneFiles(files)}`,
  },
  {
    pattern: /^Ingen kursdifferanse \(0,00 kr mot bokført fordring (.+)\)\.$/,
    replace: 'No currency difference (NOK 0.00 against booked receivable $1).',
  },
  {
    pattern: /^Ingen kursdifferanse \(0,00 kr mot bokført (.+)\)\.$/,
    replace: 'No currency difference (NOK 0.00 against booked $1).',
  },
  {
    pattern: /^Skriv et gyldig avregnet beløp i ([A-Z]{3}), eller la feltet stå tomt\.$/,
    replace: 'Enter a valid settled amount in $1, or leave the field blank.',
  },
  {
    pattern: /^Skriv et gyldig beløp i ([A-Z]{3}), eller la feltet stå tomt\.$/,
    replace: 'Enter a valid amount in $1, or leave the field blank.',
  },
  {
    pattern: /^Faktisk beløp i norske kroner som ble utbetalt til kunden \(bokført på 1500: (.+)\)\.$/,
    replace: 'Actual amount in NOK refunded to the customer (booked on 1500: $1).',
  },
  {
    pattern: /^(.+?) \(1\/20 av inkassosats (.+?)\)$/,
    replace: '$1 (1/20 of debt collection rate $2)',
  },
  {
    pattern:
      /^sendt (.+?), ny frist (.+?), totalt (.+?)(?:, gebyr (.+?))?(?:, rente (.+?))?(?:, bilag (.+?)( \(reversert\))?)?$/,
    replace: (_m, sent, due, total, fee, interest, vno, rev) =>
      `sent ${translateDateSegment(sent)}, new due date ${translateDateSegment(due)}, total ${total}${fee ? `, fee ${fee}` : ''}${interest ? `, interest ${interest}` : ''}${vno ? `, voucher ${vno}${rev ? ' (reversed)' : ''}` : ''}`,
  },
  {
    pattern: /^(\d+) dager med (.+?) p\.a\. på hovedstol (.+)\.$/,
    replace: (_m, d, rate, prin) =>
      `${d} ${d === '1' ? 'day' : 'days'} at ${rate.replace(',', '.')} p.a. on principal ${prin}.`,
  },
  {
    pattern: /^Foreslått lovbestemt rente i dag: (.+?) \((.+?) p\.a\.\)\.$/,
    replace: (_m, amt, rate) =>
      `Suggested statutory interest today: ${amt} (${rate.replace(',', '.')} p.a.).`,
  },
  {
    pattern: /^(.+?) \((\d+) dager, (.+?)\)$/,
    replace: (_m, amt, d, rate) =>
      `${amt} (${d} ${d === '1' ? 'day' : 'days'}, ${rate.replace(',', '.')})`,
  },
  {
    pattern:
      /^Fakturaen ble sendt som EHF, så kreditnotaen sendes også som EHF til (.+?) \((.+?)\) med en gang\.$/,
    replace:
      'The invoice was sent as EHF, so the credit note will also be sent as EHF to $1 ($2) right away.',
  },
  {
    pattern: /^Kreditnota (.+?) \((.+?)\) er utstedt\. (.+)$/,
    replace: (_m, num, amt, tail) => {
      let enTail: string;
      if (tail === 'Sender e-faktura (EHF) …') {
        enTail = 'Sending e-invoice (EHF) …';
      } else if (tail.startsWith('Den ble ikke sendt som EHF')) {
        enTail = `It was not sent as EHF${tail.slice('Den ble ikke sendt som EHF'.length)}`;
      } else {
        enTail = translateSendingSentence(tail);
      }
      return `Credit note ${num} (${amt}) has been issued. ${enTail}`;
    },
  },
  {
    pattern: /^Den ble ikke sendt som EHF(\.|: .+)$/,
    replace: 'It was not sent as EHF$1',
  },
  {
    pattern: /^Mva (.+)$/,
    replace: 'VAT $1',
  },
  {
    pattern: /^Merking: (.+)$/,
    replace: 'Markings: $1',
  },
  {
    pattern: /^(.+), (kontant|til banken|fra banken|omført fra tidligere faktura), bilag (.+)$/,
    replace: (_m, datePart, where, voucherNo) => {
      const enWhere =
        where === 'kontant'
          ? 'cash'
          : where === 'fra banken'
            ? 'from bank'
            : where === 'omført fra tidligere faktura'
              ? 'transferred from prior invoice'
              : 'to bank';
      const enVoucher = voucherNo
        .replace(/\bbetalt /g, 'paid ')
        .replace(/\butbetalt /g, 'refunded ')
        .replace(/agio 8060:/g, 'FX gain 8060:')
        .replace(/disagio 8160:/g, 'FX loss 8160:')
        .replace(/forskudd kunde 2900:/g, 'customer prepayment 2900:');
      return `${translateDateSegment(datePart)}, ${enWhere}, voucher ${enVoucher}`;
    },
  },
  {
    pattern: /^Faktura (.+) er markert som ubetalt\.$/,
    replace: 'Invoice $1 is marked as unpaid.',
  },
  {
    pattern: /^Innbetalingen er reversert\. Faktura (.+) er nå ubetalt\.$/,
    replace: 'The payment has been reversed. Invoice $1 is now unpaid.',
  },
  {
    pattern: /^Innbetalingen er reversert\. Det står (.+) igjen\.$/,
    replace: 'The payment has been reversed. $1 remaining.',
  },
  {
    pattern: /^Faktura (.+) er betalt\.(.*)$/,
    replace: (_m, num, rest) => {
      const trRest = rest.replace(
        /Overskytende (.+) er ført på konto 2900 Forskudd fra kunder\./,
        'Excess $1 posted to account 2900 Customer prepayments.',
      );
      return `Invoice ${num} is paid.${trRest}`;
    },
  },
  {
    pattern: /^Innbetalingen er registrert\. Det står (.+) igjen\.$/,
    replace: 'Payment recorded. $1 remaining.',
  },
  {
    pattern: /^Overskytende (.+) er ført på konto 2900 Forskudd fra kunder\.$/,
    replace: 'Excess $1 posted to account 2900 Customer prepayments.',
  },
  {
    pattern: /^Innbetaling på faktura (.+) til (.+)$/,
    replace: 'Payment on invoice $1 to $2',
  },
  {
    pattern: /^Avregnet beløp i ([A-Z]{3})$/,
    replace: 'Settled amount in $1',
  },
  {
    pattern: /^Faktisk beløp i norske kroner som kom inn på kontoen \(bokført på 1500: (.+)\)\.$/,
    replace: 'Actual amount in NOK received in the account (booked on 1500: $1).',
  },
  {
    pattern: /^Står igjen (.+)\. Mindre er en delbetaling, og resten står åpen\.$/,
    replace: 'Remaining $1. A smaller amount is a partial payment, leaving the rest open.',
  },
  {
    pattern: /^Utbetaling \/ refusjon på kreditnota (.+) til (.+)$/,
    replace: 'Payout / refund on credit note $1 to $2',
  },
  {
    pattern: /^Kreditnota (.+) er utbetalt i sin helhet\.$/,
    replace: 'Credit note $1 has been refunded in full.',
  },
  {
    pattern: /^Utbetalingen er registrert\. Det gjenstår (.+)\.$/,
    replace: 'Refund recorded. $1 remaining.',
  },
  {
    pattern: /^Kreditnota (.+) \((.+)\) er utstedt\.$/,
    replace: 'Credit note $1 ($2) has been issued.',
  },
  {
    pattern: /^Kreditnota for faktura (.+) til (.+)$/,
    replace: 'Credit note for invoice $1 to $2',
  },
  {
    pattern: /^Endre fakturadato for faktura (.+) til (.+)$/,
    replace: 'Change invoice date for invoice $1 to $2',
  },
  {
    pattern:
      /^Faktura (.+) krediteres \((.+)\) og erstattes av ny faktura (.+)\. Har du ikke sendt originalen til kunden, trenger du bare å sende den nye fakturaen\.$/,
    replace:
      'Invoice $1 will be credited ($2) and replaced by new invoice $3. If you have not sent the original to the customer, you only need to send the new invoice.',
  },
  {
    pattern: /^Faktura (.+) krediteres \((.+)\) og erstattes av ny faktura (.+)\.$/,
    replace: 'Invoice $1 will be credited ($2) and replaced by new invoice $3.',
  },
  {
    pattern: /^Bruk (.+) \(siste dag i forrige måned\)$/,
    replace: (_m, dt) => `Use ${translateDateSegment(dt)} (last day of previous month)`,
  },
  {
    pattern: /^(.+) · datert (.+)$/,
    replace: (_m, num, dt) => `${num} · dated ${translateDateSegment(dt)}`,
  },
  {
    pattern: /^(.+) · fakturadato (.+), forfall (.+)$/,
    replace: (_m, num, idt, ddt) =>
      `${num} · invoice date ${translateDateSegment(idt)}, due ${translateDateSegment(ddt)}`,
  },
  {
    pattern: /^(.+) · fakturadato (.+)$/,
    replace: (_m, num, idt) => `${num} · invoice date ${translateDateSegment(idt)}`,
  },
  {
    pattern: /^(.+) overføres automatisk til ny faktura \(bankkonto 1920 røres ikke\)$/,
    replace: '$1 transferred automatically to the new invoice (bank account 1920 is untouched)',
  },
  {
    pattern: /^Betalt \((.+)\)$/,
    replace: 'Paid ($1)',
  },
  {
    pattern: /^Delvis betalt \((.+)\)$/,
    replace: 'Partially paid ($1)',
  },
  {
    pattern: /^Fakturadato endret til (.+?)\. Ny faktura (.+?) er klar, og tidligere faktura er kreditert i bakgrunnen\.(.*)$/,
    replace: (_m, dt, repl, rest) => {
      let tr = rest
        .replace(
          /Innbetaling på (.+?) er overført automatisk\./,
          'Payment of $1 has been transferred automatically.',
        )
        .replace(
          /Husk å sende både kreditnotaen og den nye fakturaen til kunden siden originalfakturaen allerede var sendt\./,
          'Remember to send both the credit note and the new invoice to the customer since the original invoice was already sent.',
        );
      return `Invoice date changed to ${translateDateSegment(dt)}. New invoice ${repl} is ready, and the previous invoice has been credited in the background.${tr}`;
    },
  },
  {
    pattern: /^Settes når fakturaen utstedes\. Blir (\d+) hvis den utstedes med fakturadato (.+) før en annen faktura: dato, fakturanummer og et kontrollsiffer\.$/,
    replace: (_m, kidNo, dt) =>
      `Assigned when issued. Will be ${kidNo} if issued with invoice date ${translateDateSegment(dt)} before another invoice: date, invoice number, and check digit.`,
  },
  {
    pattern: /^[Nn]y fakturadato \((.+)\) er den samme som dagens fakturadato\. Velg en annen dato for å flytte fakturaen$/,
    replace: 'The new invoice date ($1) is the same as the current invoice date. Choose a different date to move the invoice.',
  },
  {
    pattern: /^[Kk]reditnotaen får dagens dato \((.+)\) etter bokføringsforskriften § 5-2-7 og GBS 1 \(kreditnotaer tilbakedateres ikke\)\. Fordi opprinnelig faktura var datert (.+), føres kreditnotaen i inneværende periode og ikke i den opprinnelige måneden$/,
    replace:
      'The credit note receives today\'s date ($1) under Bookkeeping Regulations § 5-2-7 and GBS 1 (credit notes are not backdated). Because the original invoice was dated $2, the credit note posts in the current period rather than the original month.',
  },
  {
    pattern: /^[Ff]aktura (.+) er allerede sendt til kunden via (.+)\. Når du endrer dato, opprettes både en kreditnota og en ny faktura med nytt fakturanummer og ny KID\. Husk å sende begge dokumentene til kunden$/,
    replace: (_m, num, via) => {
      const trVia = via
        .replace(/\be-post\b/g, 'email')
        .replace(/\bdelingslenke\b/g, 'share link');
      return `Invoice ${num} was already sent to the customer via ${trVia}. Changing the date creates both a credit note and a new invoice with a new invoice number and new KID. Remember to send both documents to the customer.`;
    },
  },
  {
    pattern: /^[Ff]akturadatoen \((.+)\) er tidligere enn leveringsdatoen \((.+)\)\. Salgsdokument med merverdiavgift kan som hovedregel ikke utstedes før levering$/,
    replace:
      'The invoice date ($1) is earlier than the delivery date ($2). Sales invoices with VAT generally cannot be issued before delivery.',
  },
  {
    pattern: /^[Mm]va-meldingen for (.+) er allerede sendt inn\. Kontroller om du må sende en endringsmelding under Mva etterpå$/,
    replace:
      'The VAT return for $1 has already been submitted. Check whether you need to file an amended VAT return under VAT afterwards.',
  },
  {
    pattern: /^[Dd]et finnes allerede utstedte dokumenter i (\d{4}) med en senere dato \((.+)\)\. Kontroller at fakturadato og nummerrekkefølge er i samsvar med bokføringsreglene$/,
    replace:
      'There are already issued documents in $1 with a later date ($2). Verify that the invoice date and numbering sequence comply with bookkeeping rules.',
  },
  {
    pattern: /^[Pp]erioden (\d{4}-\d{2}) er låst\. Lås opp perioden under Periodelås før du kan bokføre en faktura med denne datoen$/,
    replace:
      'Period $1 is locked. Unlock the period under Period locks before posting an invoice with this date.',
  },
  {
    pattern: /^[Rr]egnskapsåret (\d{4}) er lukket\. Åpne året på nytt under Årsavslutning før du kan bokføre en faktura med denne datoen$/,
    replace:
      'Financial year $1 is closed. Reopen the year under Year-end closing before posting an invoice with this date.',
  },
  {
    pattern: /^Purring og inkassovarsel for faktura (.+) til (.+)$/,
    replace: 'Payment reminder and debt collection notice for invoice $1 to $2',
  },
  {
    pattern: /^(Betalingspåminnelse|Purring|Inkassovarsel) nr\. (\d+) er opprettet og PDF er arkivert\.(.*)$/,
    replace: (_m, kind, num, rest) => {
      const trRest = rest.replace(/Bilag (.+) er bokført\./, 'Voucher $1 has been posted.');
      return `${translateReminderKind(kind)} no. ${num} has been created and the PDF archived.${trRest}`;
    },
  },
  {
    pattern: /^(Betalingspåminnelse|Purring|Inkassovarsel) nr\. (\d+)$/,
    replace: (_m, kind, num) => `${translateReminderKind(kind)} no. ${num}`,
  },
  {
    pattern: /^Bilag (.+) er bokført\.$/,
    replace: 'Voucher $1 has been posted.',
  },
  {
    pattern: /^Tapsfør fordring for faktura (.+) til (.+)$/,
    replace: 'Write off receivable for invoice $1 to $2',
  },
  {
    pattern: /^Faktura (.+) er tapsført med bilag (.+): (.+) på konto 7830(.*)\.$/,
    replace: (_m, num, vno, loss, rest) => {
      const trRest = rest.replace(
        /og (.+) i tilbakeført mva \(tap på krav, konto 2710\)/,
        'and $1 in reclaimed VAT (bad debt relief, account 2710)',
      );
      return `Invoice ${num} written off with voucher ${vno}: ${loss} to account 7830${trRest}.`;
    },
  },
  {
    pattern: /^Lovlig maksgrense for denne purringen er (.+)\.$/,
    replace: 'The statutory maximum fee for this reminder is $1.',
  },
  {
    pattern: /^Lovpålagt inkassovarseltekst på PDF: «(.+)»$/,
    replace: 'Statutory debt collection wording on PDF: "$1"',
  },
  {
    pattern: /^Beregnet delkreditnota inkl\. mva: (.+) \(gjenstående krediterbart: (.+)\)\.$/,
    replace: 'Calculated partial credit note incl. VAT: $1 (remaining creditable: $2).',
  },
  {
    pattern: /^Beregnet valutagevinst \(agio, konto 8060\): (.+)$/,
    replace: 'Calculated FX gain (agio, account 8060): $1',
  },
  {
    pattern: /^Beregnet valutatap \(disagio, konto 8160\): (.+)$/,
    replace: 'Calculated FX loss (disagio, account 8160): $1',
  },
  {
    pattern: /^Rediger fast faktura: (.+)$/,
    replace: 'Edit recurring invoice: $1',
  },
  {
    pattern: /^Slette den faste fakturaen «(.+)»\?$/,
    replace: 'Delete recurring invoice "$1"?',
  },
  {
    pattern: /^Oppdaterte fast faktura «(.+)»\.$/,
    replace: 'Updated recurring invoice "$1".',
  },
  {
    pattern: /^Lagret fast faktura «(.+)»\.$/,
    replace: 'Saved recurring invoice "$1".',
  },
  {
    pattern: /^Opprettet (\d+) fakturautkast\. Åpne fanen Fakturaer for å kontrollere og utstede dem\.$/,
    replace: (_m, n) =>
      `Created ${n} invoice ${n === '1' ? 'draft' : 'drafts'}. Open the Invoices tab to review and issue them.`,
  },
  {
    pattern: /^Opprettet fakturautkast for «(.+)» \((.+)\)\. Gå til fanen Fakturaer for å se over og utstede\.$/,
    replace: 'Created invoice draft for "$1" ($2). Go to the Invoices tab to review and issue.',
  },
  {
    pattern: /^Slette utkastet til (.+)\?$/,
    replace: 'Delete draft for $1?',
  },
  {
    pattern:
      /^Standard sikkerhetssperre mot misbruk for EHF er nådd \((.+) av (.+) sendte og mottatte EHF denne måneden\)\. EHF over Peppol er 100 % gratis i Myntos: send en e-post til kontakt@myntos\.no, så fjerner vi sperren kostnadsfritt\. Innkommende fakturaer mottas som vanlig\.$/,
    replace:
      'The default anti-abuse safeguard for EHF has been reached ($1 of $2 sent and received EHFs this month). EHF over Peppol is 100% free in Myntos: email kontakt@myntos.no and we will remove the safeguard free of charge. Incoming invoices are still received as normal.',
  },
  {
    pattern: /^Settes når fakturaen utstedes\. Blir (\S+) hvis den utstedes i dag før en annen faktura: dato, fakturanummer og et kontrollsiffer\.$/,
    replace:
      'Assigned when the invoice is issued. Will be $1 if issued today before another invoice: date, invoice number, and a check digit.',
  },
  {
    pattern: /^(.+) har verken organisasjonsnummer eller adresse\. § 5-1-2 krever ett av dem\. Fyll det inn under Kunder og leverandører før du utsteder\.$/,
    replace:
      '$1 has neither an organisation number nor an address. § 5-1-2 requires one of them. Fill it in under Customers & suppliers before issuing.',
  },
  {
    pattern: /^Fra (.+) skal salg til andre bokføringspliktige faktureres elektronisk \(EHF\)\. Myntos lager EHF-filen for hver utstedte faktura\. (.+)$/,
    replace: (_m, d, tail) => {
      const trTail = EXACT[tail.trim()] ?? tail;
      return `From ${translateDateSegment(d)}, sales to other businesses subject to bookkeeping obligations must be invoiced electronically (EHF). Myntos generates the EHF file for every issued invoice. ${trTail}`;
    },
  },
  {
    pattern: /^Utstedelse er endelig: fakturaen får nummer i en ubrutt serie, bokføres, og kan etterpå bare rettes med kreditnota\. (.+)$/,
    replace: (_m, tail) => {
      const trTail = EXACT[tail.trim()] ?? tail;
      return `Issuing is final: the invoice receives a number in an unbroken sequence, is posted to the accounts, and can thereafter only be corrected with a credit note. ${trTail}`;
    },
  },
  {
    pattern: /^(\d+) dager$/,
    replace: (_m, n) => `${n} ${n === '1' ? 'day' : 'days'}`,
  },

  // --- /innkommende/ dynamic patterns ---
  {
    pattern: /^Neste ubehandlede \((\d+)\) →$/,
    replace: 'Next unprocessed ($1) →',
  },
  {
    pattern: /^Åpne neste ubehandlede: (.+)$/,
    replace: 'Open next unprocessed: $1',
  },
  {
    pattern: /^(\d+) ubehandlede fakturaer i Innboks$/,
    replace: '$1 unprocessed invoices in Inbox',
  },
  {
    pattern: /^Fakturaen er i ([A-Z]{3})\. Skriv inn beløpet i norske kroner \(NOK\) slik det ble betalt fra banken\.$/,
    replace:
      'This invoice is in $1. Enter the amount in Norwegian kroner (NOK) as paid from the bank.',
  },
  {
    pattern: /^Fakturaen er i ([A-Z]{3})\. La beløp i NOK stå tomt for å bokføre på konto 2400 i ([A-Z]{3}) med Norges Banks midkurs, eller oppgi valutakurs manuelt\.$/,
    replace:
      "This invoice is in $1. Leave the NOK amount empty to post to account 2400 in $2 using Norges Bank's exchange rate, or enter an exchange rate manually.",
  },
  {
    pattern: /^Rabatt: (.+)$/,
    replace: 'Discount: $1',
  },
  {
    pattern: /^Tillegg: (.+)$/,
    replace: 'Charge: $1',
  },
  {
    pattern: /^Godkjenn hele (.+)$/,
    replace: 'Approve entire $1',
  },
  {
    pattern: /^Godkjenn (.+)$/,
    replace: 'Approve $1',
  },
  {
    pattern: /^La til (.+) i godkjente avsendere\.$/,
    replace: 'Added $1 to approved senders.',
  },

  // --- /massefakturering/ dynamic patterns ---
  {
    pattern: /^(.+?) \((\d+) kunder · (\d+) dager\)$/,
    replace: (_m, name, c, d) =>
      `${name} (${c} ${c === '1' ? 'customer' : 'customers'} · ${d} ${d === '1' ? 'day' : 'days'})`,
  },
  {
    pattern: /^(\d+) kunder · Standard frist (\d+) dager(?: · (.+))?$/,
    replace: (_m, c, d, desc) =>
      `${c} ${c === '1' ? 'customer' : 'customers'} · Default due ${d} ${d === '1' ? 'day' : 'days'}${desc ? ` · ${desc}` : ''}`,
  },
  {
    pattern: /^Avslått av (.+)$/,
    replace: 'Declined by $1',
  },
  {
    pattern: /^Kundegruppen «(.+)» er opprettet\.$/,
    replace: 'Customer group "$1" has been created.',
  },
  {
    pattern: /^Slette kundegruppen «(.+)»\? Kundene blir ikke slettet\.$/,
    replace: 'Delete customer group "$1"? The customers will not be deleted.',
  },
  {
    pattern: /^Opprettet (\d+) fakturautkast for «(.+)» \(samlet (.+)\)\.$/,
    replace: 'Created $1 invoice drafts for "$2" (total $3).',
  },
  {
    pattern: /^Opprettet (\d+) varsler med arkivert PDF\.$/,
    replace: (_m, n) => `Created ${n} ${n === '1' ? 'notice' : 'notices'} with archived PDF.`,
  },
  {
    pattern: /^Bygget inkassopakke med (\d+) saker\. Klar for CSV-nedlasting\.$/,
    replace: (_m, n) =>
      `Built debt collection package with ${n} ${n === '1' ? 'case' : 'cases'}. Ready for CSV download.`,
  },
  {
    pattern: /^Aktiv \((.+)\)$/,
    replace: 'Active ($1)',
  },
  {
    pattern: /^Åpnet (\d+) ganger$/,
    replace: 'Opened $1 times',
  },
  {
    pattern: /^Sist åpnet (.+)$/,
    replace: (_m, ts) => `Last opened ${translateDateSegment(ts)}`,
  },
  {
    pattern: /^Akseptert av (.+)$/,
    replace: 'Accepted by $1',
  },
  {
    pattern: /^Dokumentet er sendt til (.+)\.$/,
    replace: 'Document sent to $1.',
  },
  {
    pattern: /^Utsending feilet: (.+)\.$/,
    replace: 'Dispatch failed: $1.',
  },
  {
    pattern: /^Fjern (.+) fra (.+)$/,
    replace: 'Remove $1 from $2',
  },
  {
    pattern: /^Fjern (.+)$/,
    replace: 'Remove $1',
  },

  // --- /parter/ dynamic patterns ---
  {
    pattern: /^Registerkontroll fullført for (\d+) parter: (\d+) varsler funnet\.$/,
    replace: (_m, n, w) =>
      `Registry check completed for ${n} parties: ${w} ${w === '1' ? 'warning' : 'warnings'} found.`,
  },
  {
    pattern: /^Brønnøysundregistrene var midlertidig utilgjengelig for (\d+) oppslag\. Prøv igjen senere\.$/,
    replace: 'Brønnøysundregistrene was temporarily unavailable for $1 lookups. Please try again later.',
  },
  {
    pattern: /^Registerkontroll fullført: ingen varsler for (\d+) kontrollerte organisasjonsnumre\.$/,
    replace: 'Registry check completed: no warnings for $1 checked organisation numbers.',
  },
  {
    pattern: /^(.+) er lagret som nr\. (\d+)\.$/,
    replace: '$1 saved as no. $2.',
  },
  {
    pattern: /^slettet fra Enhetsregisteret (.+)$/,
    replace: (_m, d) => `deleted from Enhetsregisteret ${translateDateSegment(d)}`,
  },

  // --- /produkter/ dynamic patterns ---
  {
    pattern: /^Rediger produkt (.+)$/,
    replace: 'Edit product $1',
  },
  {
    pattern: /^Slette produktet «(.+)» \((.+)\)\?$/,
    replace: 'Delete product "$1" ($2)?',
  },
  {
    pattern: /^Oppdaterte (.+) \((.+)\)\.$/,
    replace: 'Updated $1 ($2).',
  },
  {
    pattern: /^(.+) er lagret som produkt nr\. (.+)\.$/,
    replace: '$1 saved as product no. $2.',
  },

  // --- /tilbud/ dynamic patterns ---
  {
    pattern: /^Rediger (tilbud|ordrebekreftelse) (.+)$/,
    replace: (_m, kind, num) => `Edit ${translateDocKind(kind)} ${num}`,
  },
  {
    pattern: /^(Tilbud|Ordrebekreftelse) (.+) \(PDF\)$/,
    replace: (_m, kind, num) => `${translateDocKind(kind)} ${num} (PDF)`,
  },
  {
    pattern: /^(Tilbud|Ordrebekreftelse) (.+) er gjort om til fakturautkast \((.+) inkl\. mva\)\. Ingenting er bokført ennå\.$/,
    replace: (_m, kind, num, amt) =>
      `${translateDocKind(kind)} ${num} has been converted to an invoice draft (${amt} incl. VAT). Nothing has been posted yet.`,
  },
  {
    pattern: /^(Tilbud|Ordrebekreftelse) (.+) er oppdatert\.$/,
    replace: (_m, kind, num) => `${translateDocKind(kind)} ${num} has been updated.`,
  },
  {
    pattern: /^(Tilbud|Ordrebekreftelse) (.+) er lagret som utkast\.$/,
    replace: (_m, kind, num) => `${translateDocKind(kind)} ${num} has been saved as a draft.`,
  },
  {
    pattern: /^Slette utkastet (.+) til (.+)\? Dette kan ikke angres\.$/,
    replace: 'Delete draft $1 for $2? This cannot be undone.',
  },
  {
    pattern: /^Utløpt (.+)$/,
    replace: (_m, d) => `Expired ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Frist (.+)$/,
    replace: (_m, d) => `Deadline ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Levering (.+)$/,
    replace: (_m, d) => `Delivery ${translateDateSegment(d)}`,
  },
  {
    pattern: /^(.+) eks\. mva$/,
    replace: '$1 excl. VAT',
  },
  {
    pattern: /^Språk: (Engelsk|Norsk)$/,
    replace: (_m, lang) => `Language: ${lang === 'Engelsk' ? 'English' : 'Norwegian'}`,
  },
  {
    pattern: /^Dokumentrabatt: (.+)$/,
    replace: 'Document discount: $1',
  },
  {
    pattern: /^Sjekk linje (\d+): fyll inn beskrivelse, gyldig antall over 0, pris og rabatt\.$/,
    replace: 'Check line $1: enter a description, valid quantity above 0, price, and discount.',
  },
  {
    pattern: /^Linje (\d+): (antall|pris|rabatt) må være et gyldig tall\.$/,
    replace: (_m, n, field) => {
      const label = field === 'antall' ? 'quantity' : field === 'pris' ? 'price' : 'discount';
      return `Line ${n}: ${label} must be a valid number.`;
    },
  },

  // --- /vis-dokument/ dynamic patterns ---
  {
    pattern: /^Dato (.+)$/,
    replace: (_m, d) => `Date ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Svarfrist (.+)$/,
    replace: (_m, d) => `Response deadline ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Org\.nr\. (.+)$/,
    replace: 'Org. no. $1',
  },
  {
    pattern: /^Referanse: (.+)$/,
    replace: 'Reference: $1',
  },
  {
    pattern: /^Allerede registrert innbetalt: (.+)$/,
    replace: 'Already recorded as paid: $1',
  },
  {
    pattern: /^Rabatt (.+) %$/,
    replace: 'Discount $1%',
  },
  {
    pattern: /^Bekreftet · (.+)$/,
    replace: (_m, ts) => `Confirmed · ${translateDateSegment(ts)}`,
  },
  {
    pattern: /^Bekreftet av (.+)$/,
    replace: (_m, rest) => `Confirmed by ${translateDateSegment(rest)}`,
  },
  {
    pattern: /^Registrert av (.+)$/,
    replace: 'Recorded by $1',
  },
  {
    pattern: /^Begrunnelse: (.+)$/,
    replace: 'Reason: $1',
  },
  {
    pattern: /^Vedlegg \((\d+)\)$/,
    replace: 'Attachments ($1)',
  },
  {
    pattern: /^Vedlegg på (faktura|kreditnota) (.+) til (.+)$/,
    replace: (_m, kind, num, buyer) =>
      `Attachments on ${translateDocKind(kind)} ${num} for ${buyer}`,
  },
  {
    pattern: /^Vedlegg på utkast til (.+)$/,
    replace: 'Attachments on draft for $1',
  },
  {
    pattern: /^(\d+) av (\d+) filer · (.+) av 15 MB for EHF$/,
    replace: '$1 of $2 files · $3 of 15 MB for EHF',
  },
  {
    pattern: /^(\d+) vedlegg i EHF: (.+?) · (\d+) kun på portal\/e-post: (.+)$/,
    replace: (_m, n1, f1, n2, f2) =>
      `${n1} ${n1 === '1' ? 'attachment' : 'attachments'} in EHF: ${f1} · ${n2} on portal/email only: ${f2}`,
  },
  {
    pattern: /^(\d+) vedlegg i EHF: (.+)$/,
    replace: (_m, n, files) =>
      `${n} ${n === '1' ? 'attachment' : 'attachments'} in EHF: ${files}`,
  },
  {
    pattern: /^(\d+) kun på portal\/e-post: (.+)$/,
    replace: '$1 on portal/email only: $2',
  },
  {
    pattern: /^Mangler felt (.+)$/,
    replace: 'Missing field $1',
  },
  {
    pattern: /^Laster opp (.+) …$/,
    replace: 'Uploading $1 …',
  },
  {
    pattern: /^Filen «(.+)» er tom\.$/,
    replace: 'The file "$1" is empty.',
  },
  {
    pattern: /^Filen «(.+)» er over 10 MB\.$/,
    replace: 'The file "$1" exceeds 10 MB.',
  },
  {
    pattern: /^En faktura kan ha maks (\d+) vedlegg\.$/,
    replace: 'An invoice can have at most $1 attachments.',
  },
  {
    pattern: /^Rediger (kunde|leverandør) nr\. (.+)$/,
    replace: (_m, kind, num) => `Edit ${kind === 'kunde' ? 'customer' : 'supplier'} no. ${num}`,
  },
  {
    pattern: /^(.+) \(nr\. (.+)\) er oppdatert\.$/,
    replace: '$1 (no. $2) has been updated.',
  },
  {
    pattern: /^Neste løpenummer i (\d{4})$/,
    replace: 'Next sequence number in $1',
  },
  {
    pattern: /^Høyeste utstedte i (\d{4}) er (.+)\. Minste tillatte løpenummer er (\d+)\.$/,
    replace: 'Highest issued in $1 is $2. Minimum allowed sequence number is $3.',
  },
  {
    pattern: /^Høyeste utstedte nummer er (.+)\. Minste tillatte nummer er (\d+)\.$/,
    replace: 'Highest issued number is $1. Minimum allowed number is $2.',
  },
  {
    pattern: /^Ingen dokumenter utstedt i (\d{4})-serien ennå\. Minste tillatte løpenummer er (\d+)\.$/,
    replace: 'No documents issued in the $1 series yet. Minimum allowed sequence number is $2.',
  },
  {
    pattern: /^Ingen dokumenter utstedt i fortløpende serie ennå\. Minste tillatte nummer er (\d+)\.$/,
    replace: 'No documents issued in the continuous series yet. Minimum allowed number is $1.',
  },
  {
    pattern: /^Fakturanummereringen er oppdatert\. Neste dokument får nummer (.+)\.$/,
    replace: 'Invoice numbering updated. The next document will receive number $1.',
  },
  {
    pattern: /^Fakturaserien for (\d{4}) kan ikke gå bakover\. Minste tillatte nummer er (\d+) \((.+)\)\.$/,
    replace: 'The invoice series for $1 cannot move backwards. Minimum allowed number is $2 ($3).',
  },
  {
    pattern: /^Fakturaserien kan ikke gå bakover\. Minste tillatte nummer er (\d+) \((.+)\)\.$/,
    replace: 'The invoice series cannot move backwards. Minimum allowed number is $1 ($2).',
  },
  {
    pattern: /^Fakturaserien kan ikke gå bakover\. Minste tillatte nummer er (\d+)\.$/,
    replace: 'The invoice series cannot move backwards. Minimum allowed number is $1.',
  },
  {
    pattern: /^Viser (\d+) av (\d+) dokumenter$/,
    replace: 'Showing $1 of $2 documents',
  },
  {
    pattern: /^Sortert etter (Nr\.|Dato|Kjøper|Beløp|Status), (stigende|synkende)$/,
    replace: (_m, col, dir) => {
      const enCol: Record<string, string> = {
        'Nr.': 'No.',
        Dato: 'Date',
        Kjøper: 'Buyer',
        Beløp: 'Amount',
        Status: 'Status',
      };
      return `Sorted by ${enCol[col] ?? col}, ${dir === 'stigende' ? 'ascending' : 'descending'}`;
    },
  },
  {
    pattern: /^(\d+) sifre \((.+)\)$/,
    replace: '$1 digits ($2)',
  },
  {
    pattern: /^Bindestrek \((.+)\)$/,
    replace: 'Hyphen ($1)',
  },
  {
    pattern: /^Ingen skilletegn \((.+)\)$/,
    replace: 'No separator ($1)',
  },
  {
    pattern:
      /^Kopi opprettet som nytt utkast fra (faktura|kreditnota) (.+)\. Kontroller datoer, linjer og beløp før du utsteder\.$/,
    replace: (_m, kind, num) =>
      `Copied as a new draft from ${translateDocKind(kind)} ${num}. Check dates, lines, and amounts before issuing.`,
  },
  {
    pattern:
      /^Kopi opprettet som nytt utkast fra utkastet\. Kontroller datoer, linjer og beløp før du utsteder\.$/,
    replace: 'Copied as a new draft from the draft. Check dates, lines, and amounts before issuing.',
  },
  {
    pattern: /^(.+?) Fakturaen lagres likevel med kjøperen slik du skrev den\.$/,
    replace: '$1 The invoice will still be saved with the buyer as you entered it.',
  },
  {
    pattern: /^Forfallsdato er oppdatert til (.+)\.$/,
    replace: (_m, d) => `Due date updated to ${translateDateSegment(d)}.`,
  },
  {
    pattern: /^Faktura (.+)$/,
    replace: 'Invoice $1',
  },
  {
    pattern: /^Kreditnota (.+)$/,
    replace: 'Credit note $1',
  },
  {
    pattern: /^Velg leverandørfaktura (.+) for bankbetaling$/,
    replace: 'Select supplier invoice $1 for bank payment',
  },
  {
    pattern: /^1 faktura valgt · Totalt (.+)$/,
    replace: '1 invoice selected · Total $1',
  },
  {
    pattern: /^(\d+) fakturaer valgt · Totalt (.+)$/,
    replace: '$1 invoices selected · Total $2',
  },
  {
    pattern: /^(\d+) fakturaer valgt \(flere valutaer\)$/,
    replace: '$1 invoices selected (multiple currencies)',
  },
];

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
