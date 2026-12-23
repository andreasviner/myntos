/**
 * English translations for `/kid-og-ocr/` (OCR-avtale og KID i banken).
 */

import type { TranslationBundle } from '../../types';
import { PUBLIC_SHARED_EXACT } from "./public_shared";

const EXACT: Record<string, string> = {
  ...PUBLIC_SHARED_EXACT,
  'Slik setter du opp OCR-avtale (KID) i banken | Myntos':
    'How to set up an OCR (KID) agreement with your bank | Myntos',
  'OCR-avtale og KID': 'OCR agreement and KID',
  'Slik setter du opp OCR-avtale (KID) i banken':
    'How to set up an OCR (KID) agreement with your bank',
  'For å motta fakturabetalinger med KID i Norge må mottakerkontoen din ha en aktiv OCR-avtale i banken. Her er alt du trenger å vite om priser, gebyrfeller, valg av KID-lengde og oppsett bank for bank, slik at det fungerer første gang i Myntos.':
    'To receive invoice payments with KID in Norway, the receiving bank account must have an active OCR agreement with your bank. Here is everything you need to know about fees, fee traps, choosing a KID length, and bank-by-bank setup so it works on the first try in Myntos.',
  'Innhold på siden': 'Page contents',
  'Dine KID-innstillinger': 'Your KID settings',
  'Dine KID- og OCR-innstillinger for': 'Your KID and OCR settings for',
  'Se og lagre KID-stil, fast eller variabel lengde og kontrollsiffer mens du fyller ut bankens OCR-skjema. Du kan også åpne de samme innstillingene rett fra Faktura.':
    'View and save KID style, fixed or variable length, and check digit while filling out your bank OCR form. You can also open the same settings directly from Invoices.',
  'Hva er OCR?': 'What is OCR?',
  'Priser og gebyrfelle': 'Fees and fee trap',
  'KID-format og lengde': 'KID format and length',
  'Viktig i skjemaet': 'Key order form rules',
  'Bank for bank': 'Bank by bank',
  'Skru på i Myntos': 'Enable in Myntos',
  'Har du allerede fått bekreftet OCR-avtale fra banken?':
    'Already have a confirmed OCR agreement from your bank?',
  'Slå den på og still inn KID-lengde og modulus direkte på bankkontoen din.':
    'Enable it and configure KID length and modulus directly on your bank account.',
  'Åpne kontoinnstillinger →': 'Open account settings →',
  'Hva er OCR-avtale, og hvorfor kan jeg ikke bare slå på KID?':
    'What is an OCR agreement, and why can I not just turn KID on?',
  'OCR Giro': 'OCR Giro',
  '(driftet av Mastercard Payment Services, tidligere Nets) er bankinfrastrukturen i Norge som knytter KID-nummer til en bestemt mottakerkonto. Hver gang en kunde legger inn et KID-nummer i nettbanken sin, sjekker kundens bank både at kontrollsifferet stemmer og at mottakerkontoen har en aktiv OCR-avtale i registeret.':
    '(operated by Mastercard Payment Services, formerly Nets) is the Norwegian banking infrastructure that links KID numbers to a specific receiving bank account. Whenever a customer enters a KID in their online bank, the buyer bank checks both that the check digit is valid and that the receiving account holds an active OCR agreement in the registry.',
  'Hvis kontoen din': 'If your account does',
  'har aktiv OCR-avtale, avviser kundens bank betalingen med feilmelding (ofte vist som':
    'hold an active OCR agreement, the customer bank rejects the payment with an error (often shown as',
  'eller at mottakerkontoen ikke støtter KID). Det samme skjer hvis KID-en har en annen lengde eller et annet kontrollsiffer (modulus) enn det som står i avtalen din.':
    'or that the receiving account does not support KID). The same happens if the KID uses a different digit length or check digit (modulus) than what is registered in your agreement.',
  'Derfor er KID slått av som standard i Myntos. Sender du bare noen få fakturaer i måneden, trenger du ikke OCR-avtale i det hele tatt: kunden betaler da helt vanlig til kontonummeret ditt med fakturanummeret i meldingsfeltet, uten faste bankgebyrer.':
    'That is why KID is turned off by default in Myntos. If you only send a handful of invoices per month, you do not need an OCR agreement at all: your customer simply pays to your account number with the invoice number in the payment message field, with zero recurring bank fees.',
  'Hva koster en OCR-avtale, og gebyrfellen mange overser':
    'What an OCR agreement costs, and the fee trap many miss',
  'Prisene varierer fra bank til bank, men for en vanlig norsk bedriftskonto ligger en OCR-avtale typisk i dette området (sjekk alltid gjeldende prisliste hos din bank og se vår oversikt over':
    'Prices vary by bank, but for a standard Norwegian business account an OCR agreement typically falls in this range (always verify your bank price list and see our overview of',
  'bankpriser for bedrift': 'business bank prices',
  'Typiske bankpriser for OCR-avtale': 'Typical bank fees for an OCR agreement',
  Etablering: 'Setup fee',
  'ca. 300–500 kr': 'approx. 300–500 kr',
  'Engangsgebyr (opptil 600 kr i enkelte storbanker)':
    'One-time fee (up to 600 kr at some large banks)',
  Månedspris: 'Monthly fee',
  'ca. 80–110 kr/mnd': 'approx. 80–110 kr/month',
  'Fast avgift per konto med OCR-avtale': 'Fixed monthly fee per account with an OCR agreement',
  'Per innbetaling med KID': 'Per incoming KID payment',
  'ca. 2,00–2,50 kr': 'approx. 2.00–2.50 kr',
  'Stykkpris per innkommende KID-betaling': 'Per-transaction fee for each incoming KID payment',
  'Viktig gebyrfelle ved OCR-avtale': 'Important fee trap with an OCR agreement',
  'Pass på gebyret for «Innbetaling uten KID» (ca. 2,50 kr)':
    'Watch out for the "Incoming payment without KID" fee (approx. 2.50 kr)',
  'På nyere innbetalingsavtaler i banken, som DNBs':
    'On modern bank payment agreements, such as DNB',
  Innbetalingsavtale: 'Innbetalingsavtale',
  ', tas det et eget transaksjonsgebyr på rundt':
    ', a separate transaction fee of around',
  for: 'is charged for',
  'hver eneste eksterne innbetaling uten KID': 'every single external incoming transfer without KID',
  'til kontoen med avtale. Det gjelder altså refusjoner, vanlige overføringer uten KID, MVA-tilgodebeløp og utbetalinger fra Vipps eller Stripe.':
    'to the account covered by the agreement. That includes refunds, ordinary non-KID transfers, VAT refunds, and payouts from Vipps or Stripe.',
  'Overføringer mellom dine egne kontoer i samme bank er derimot normalt':
    'Internal transfers between your own accounts in the same bank are normally',
  'Sparetips:': 'Money-saving tip:',
  'Hvis du mottar mange innkommende overføringer uten KID, kan du opprette en egen underkonto i nettbanken kun for kundeinnbetalinger med KID, og la andre innbetalinger gå til driftskontoen.':
    'If you receive many incoming transfers without KID, open a dedicated sub-account in your online bank solely for customer KID invoices, and keep other incoming transfers on your main operating account.',
  'Velg riktig KID-format og lengde (banken mot Myntos)':
    'Choose the right KID format and length (bank vs. Myntos)',
  'De fleste norske banker og Nets krever at du oppgir':
    'Most Norwegian banks and Nets require you to register',
  'faste KID-lengder': 'fixed KID lengths',
  'i bestillingsskjemaet, ikke «variabel lengde». DNB gir deg for eksempel tre felter:':
    'in the order form, not "variable length". For example, DNB provides three fields:',
  'I Myntos kan du stille inn både KID-stil, fast eller variabel lengde og modulus per bankkonto rett øverst på denne siden (når du er innlogget), under «KID-innstillinger» på':
    'In Myntos you can configure KID style, fixed or variable length, and modulus per bank account right at the top of this page (when signed in), under "KID settings" on',
  'eller under': 'or under',
  '. Under ser du de ryddigste oppsettene som passer rett inn i bankens skjema:':
    '. Below are the cleanest setups that map straight onto your bank form:',
  'Oppsett i Myntos': 'Setup in Myntos',
  'Hva du fyller inn i banken': 'What to enter in your bank',
  'Eksempel på KID (13.12.2026)': 'Example KID (13 Dec 2026)',
  'Fast lengde, dato + fakturanummer': 'Fixed length, date + invoice number',
  '«Dato + fakturanummer», fast': '"Date + invoice number", fixed',
  'siffer, Modulus 10': 'digits, Modulus 10',
  Modulus: 'Modulus',
  '(eller': '(or',
  'stå tomme': 'blank',
  '(faktura 1, 12 siffer)': '(invoice 1, 12 digits)',
  '(faktura 42, 12 siffer)': '(invoice 42, 12 digits)',
  '(15 siffer)': '(15 digits)',
  'Hvis du vil se utstedelsesdato og fakturanummer rett i KID-en. 12 siffer dekker 1–999; 15 siffer dekker opptil 999 999 fakturaer.':
    'If you want the issue date and invoice number visible inside the KID. 12 digits cover 1–999; 15 digits cover up to 999,999 invoices.',
  'Fast lengde, år + fakturanummer': 'Fixed length, year + invoice number',
  '«År + fakturanummer», fast': '"Year + invoice number", fixed',
  '(faktura 5)': '(invoice 5)',
  '(faktura 42 / 2026-0042)': '(invoice 42 / 2026-0042)',
  'Kort, fast 10-sifret KID med lesbart årstall foran. Gir plass til opptil 99 999 fakturaer i året.':
    'Short, fixed 10-digit KID with a readable year prefix. Fits up to 99,999 invoices per year.',
  'Fast lengde, kun fakturanummer': 'Fixed length, invoice number only',
  '«Kun fakturanummer», fast': '"Invoice number only", fixed',
  '(faktura 42)': '(invoice 42)',
  '(faktura 2026-0001)': '(invoice 2026-0001)',
  'Kort, fast KID uansett volum, og gir plass til hele årsbaserte fakturanumre som':
    'Short, fixed KID at any volume, and fits full yearly invoice numbers like',
  'uten avkorting.': 'without truncation.',
  'Variabel lengde, dato + fakturanummer': 'Variable length, date + invoice number',
  '«Dato + fakturanummer», «Automatisk (variabel lengde)», Modulus 10':
    '"Date + invoice number", "Automatic (variable length)", Modulus 10',
  '(faktura 1–9: 10 siffer)': '(invoices 1–9: 10 digits)',
  '(faktura 10–99: 11 siffer)': '(invoices 10–99: 11 digits)',
  '(faktura 100–999: 12 siffer)': '(invoices 100–999: 12 digits)',
  'Enkle, lesbare KID-er uten ledende nuller for fortløpende fakturanumre 1 til 999. Husk å utvide lengden før faktura 1 000.':
    'Simple, readable KIDs without leading zeros for sequential invoices 1 to 999. Remember to expand the bank lengths before invoice 1,000.',
  'Tips om årsbaserte fakturanumre og Modulus': 'Tips on yearly invoice numbers and Modulus',
  'Bruker du årsbasert fakturanummer (f.eks. 2026-0001)?':
    'Using yearly invoice numbers (e.g. 2026-0001)?',
  'Nye selskaper i Myntos starter med årsbasert nummerering som':
    'New companies in Myntos start with yearly numbering such as',
  ', som inneholder 8 siffer (': ', which contains 8 digits (',
  '). Velger du «Dato + fakturanummer» med variabel lengde, blir KID-en da':
    '). If you choose "Date + invoice number" with variable length, the KID will be',
  '17 siffer': '17 digits',
  '). Vil du ha en kortere, fast lengde som aldri endrer seg, velg':
    '). If you prefer a shorter, fixed length that never changes, choose',
  '«Kun fakturanummer» med fast 10 siffer': '"Invoice number only" with fixed 10 digits',
  ') eller': ') or',
  '«Dato + fakturanummer» med fast 17 siffer': '"Date + invoice number" with fixed 17 digits',
  '. Du ser alltid eksakt antall siffer i forhåndsvisningen på bankkontoen under':
    '. You can always check the exact digit count in the live preview on the bank account under',
  'og i «Forventet KID i dag» under': 'and in "Expected KID today" under',
  '→ Innstillinger.': '→ Settings.',
  'Modulus 10 eller 11?': 'Modulus 10 or 11?',
  'Velg alltid': 'Always choose',
  'Modulus 10': 'Modulus 10',
  'hvis du bestiller en ny avtale. Har du allerede en eldre OCR-avtale med Modulus 11, støtter Myntos det også under bankkontoens OCR-innstillinger.':
    'when ordering a new agreement. If you already have an older OCR agreement using Modulus 11, Myntos supports that too under the bank account OCR settings.',
  'Fire ting du alltid må huske i bankens bestillingsskjema':
    'Four things to always remember in your bank order form',
  'Sett «Må alle betalinger ha KID?» til Nei':
    'Set "Require KID on all payments?" to No',
  'Noen banker kaller dette «Tvungen KID» eller «Kun betalinger med KID». Velger du':
    'Some banks call this "Tvungen KID" (forced KID) or "KID-only payments". If you choose',
  ', avviser banken alle refusjoner, oppgjør og kundebetalinger som mangler KID. Velg alltid':
    ', the bank rejects all refunds, payouts, and customer transfers that lack a KID. Always choose',
  'Velg «Annet ERP» og skriv Myntos': 'Choose "Other ERP" and type Myntos',
  'Myntos er foreløpig ikke forhåndsoppført som Nets Datasentral (':
    'Myntos is not currently pre-listed as a Nets Datasentral (',
  ') eller bank-SFTP-partner i bankenes nedtrekkslister. Velg':
    ') or bank SFTP partner in bank dropdown menus. Choose',
  '«Annet ERP»': '"Annet ERP" (Other ERP)',
  '«Annet regnskapssystem»': '"Annet regnskapssystem" (Other accounting system)',
  'og skriv': 'and type',
  'i feltet.': 'in the field.',
  'Velg levering via nettbank, ikke direkte ERP':
    'Choose delivery via online bank, not direct ERP',
  'Velg levering': 'Choose delivery',
  'via nettbank': 'via online bank',
  '«Via DNB nettbank til mitt ERP/regnskapssystem»':
    '"Via DNB nettbank til mitt ERP/regnskapssystem"',
  '). Direkte ERP-levering krever en Nets Datasentral':
    '). Direct ERP delivery asks for a Nets Datasentral',
  'eller en dyr bankintegrasjonspakke. Myntos henter KID-er automatisk via live PSD2-bankkobling, og importerer manuelle':
    'or adds an expensive bank ERP package. Myntos automatically picks up incoming KIDs via live PSD2 bank sync, and imports manual',
  '- og': 'and',
  '-filer gratis (0 kr) under': 'files for free (0 kr) under',
  'Hopp over tillegg og last ned PDF-kvittering':
    'Skip add-ons and download the confirmation PDF',
  'I bestillingsveiviseren foreslår banken ofte':
    'In the order wizard, banks often pitch',
  AvtaleGiro: 'AvtaleGiro',
  ', betalte ERP-filpakker eller': ', paid ERP file packages, or',
  '. Hopp over alt du ikke trenger, og last ned ordrebekreftelsen som PDF med en gang etter signering (DNB sender den for eksempel ikke på e-post).':
    '. Skip anything you do not need, and download the order confirmation PDF immediately after signing (for example, DNB does not email it).',
  'Slik bestiller du bank for bank': 'How to order, bank by bank',
  'Menyveiene i norske nettbanker endres iblant, men feltene banken trenger er de samme. Velg banken din under for konkret oppsett.':
    'Menu paths in Norwegian online banks change occasionally, but the fields each bank needs stay the same. Pick your bank below for concrete instructions.',
  'Nettbank Bedrift · DNB Innbetalingsavtale': 'Nettbank Bedrift · DNB Innbetalingsavtale',
  'Logg inn i': 'Sign in to',
  'DNB Nettbank Bedrift': 'DNB Nettbank Bedrift',
  'og åpne': 'and open',
  'Filoverføring → Fakturere med KID': 'Filoverføring → Fakturere med KID',
  '(eller søk etter': '(or search for',
  'Innbetalingsavtale / OCR': 'Innbetalingsavtale / OCR',
  Tjenestebutikken: 'Tjenestebutikken',
  'Velg bedriftskontoen som skal motta kundeinnbetalinger. Vurder en egen underkonto hvis hovedkontoen mottar mange overføringer uten KID.':
    'Select the business account that will receive customer payments. Consider a dedicated sub-account if your main account receives many transfers without KID.',
  'Under regnskapssystem velger du': 'Under accounting system, select',
  'og skriver': 'and type',
  'manuelt.': 'manually.',
  'Velg filformat': 'Choose file format',
  'og kontrollsiffer': 'and check digit',
  'Fyll inn KID-lengde i feltene': 'Enter KID lengths in the fields',
  ': enten': ': either',
  '10, 11 og 12': '10, 11, and 12',
  '(for variabel «Dato + fakturanummer» på faktura 1–999), eller kun':
    '(for variable "Date + invoice number" on invoices 1–999), or just',
  'en fast lengde': 'one fixed length',
  '(f.eks.': '(e.g.',
  'med «Kun fakturanummer», eller': 'with "Invoice number only", or',
  'med «Dato + fakturanummer»).': 'with "Date + invoice number").',
  Sett: 'Set',
  '«Må alle betalinger ha KID?»': '"Må alle betalinger ha KID?" (Require KID on all payments?)',
  til: 'to',
  'Under fillevering velger du': 'Under file delivery, choose',
  '. Ikke velg «Direkte til mitt ERP/regnskapssystem» (den spør etter Nets':
    '. Do not choose "Direkte til mitt ERP/regnskapssystem" (it asks for a Nets',
  'eller krever egen ERP-filavtale).': 'or requires a separate ERP file contract).',
  'På steg 3 (tilleggstjenester) hopper du over': 'On Step 3 (add-on services), skip',
  'hvis du bare skal fakturere med KID.': 'if you only want to invoice with KID.',
  'Signer bestillingen og': 'Sign the order and',
  'last ned ordrebekreftelsen som PDF med en gang':
    'download the order confirmation PDF immediately',
  '. DNB sender den ikke på e-post.': '. DNB does not send it by email.',
  'Prisnivå hos DNB:': 'Pricing at DNB:',
  'Standard DNB Innbetalingsavtale koster normalt ca. 300 kr i etablering, ca. 90 kr/mnd, ca. 2,25 kr per innbetaling med KID og ca. 2,50 kr per ekstern innbetaling uten KID (interne overføringer mellom egne DNB-kontoer er 0 kr). Kontroller oppdatert pris i DNBs prisliste før du signerer.':
    'A standard DNB Innbetalingsavtale typically costs approx. 300 kr setup, approx. 90 kr/month, approx. 2.25 kr per incoming KID payment, and approx. 2.50 kr per external payment without KID (internal transfers between your own DNB accounts are 0 kr). Check the current DNB price list before signing.',
  'SpareBank 1 (SMN, Østlandet, Sør-Norge, Nord-Norge m.fl.)':
    'SpareBank 1 (SMN, Østlandet, Sør-Norge, Nord-Norge, etc.)',
  'Nettbank Bedrift · Faktura med KID (OCR)': 'Nettbank Bedrift · Invoice with KID (OCR)',
  'Nettbank Bedrift': 'Nettbank Bedrift',
  'eller åpne bedriftssidene til din lokale SpareBank 1-bank under':
    'or open the business pages of your regional SpareBank 1 bank under',
  'Bedrift → Daglig drift / Regnskap → Faktura med KID (OCR)':
    'Bedrift → Daglig drift / Regnskap → Faktura med KID (OCR)',
  '. Du kan også be bedriftsrådgiveren din om bestillingsskjema.':
    '. You can also ask your business advisor for the order form.',
  'Velg mottakerkontoen og oppgi': 'Choose the receiving account and select',
  'med navn': 'with the name',
  'Be om levering av': 'Request delivery of',
  '- eller': 'or',
  '-filer via nettbank, slik at du slipper dyre SFTP- eller integrasjonspakker (for eksempel tar enkelte SpareBank 1-banker 5 000 kr for SFTP-mottak).':
    'files via online banking so you avoid costly SFTP or ERP packages (for instance, some SpareBank 1 banks charge 5,000 kr for SFTP setup).',
  Velg: 'Choose',
  ', fast KID-lengde (anbefalt:': ', fixed KID length (recommended:',
  'for «Kun fakturanummer», eller': 'for "Invoice number only", or',
  'for «Dato + fakturanummer»; eventuelt': 'for "Date + invoice number"; or alternatively',
  'ved variabel lengde), og oppgi at kontoen fortsatt skal ta imot betalinger uten KID.':
    'for variable length), and state that the account must still accept payments without KID.',
  'Prisnivå i SpareBank 1:': 'Pricing at SpareBank 1:',
  'Prisene settes av hver lokal SpareBank 1-bank og ligger normalt rundt 250–500 kr i etablering, 65–95 kr/mnd og 1,50–2,50 kr per KID-innbetaling.':
    'Prices are set by each regional SpareBank 1 bank and typically run around 250–500 kr setup, 65–95 kr/month, and 1.50–2.50 kr per KID payment.',
  'Nordea (Nordea Business)': 'Nordea (Nordea Business)',
  'Nordea Business · OCR-avtale': 'Nordea Business · OCR agreement',
  'Nordea Business': 'Nordea Business',
  '(eller Corporate Netbank) og se under': '(or Corporate Netbank) and look under',
  'Konto og betalinger': 'Konto og betalinger',
  etter: 'for',
  'OCR-avtale': 'OCR agreement',
  '. Finner du ikke skjemaet i din nettbankversjon, send en melding til Kundeservice Bedrift inne i nettbanken og be om avtaleskjema for OCR.':
    '. If you do not see the form in your online bank version, message Nordea Business Customer Service inside online banking to request the OCR agreement form.',
  'Velg mottakerkonto og oppgi': 'Select the receiving account and enter',
  'under annet regnskapssystem. Velg returfiler (OCR /':
    'under other accounting system. Choose return files (OCR /',
  ') via nettbank, slik at du slipper etablering av Corporate Access Account Reporting.':
    ') via online banking so you avoid Corporate Access Account Reporting setup fees.',
  'Sett kontrollmetode til': 'Set check-digit method to',
  ', legg inn KID-lengde (Nordea støtter normalt opptil tre lengder mellom 4 og 25 siffer, for eksempel fast':
    ', enter KID length (Nordea normally supports up to three lengths between 4 and 25 digits, e.g. fixed',
  ', eller': ', or',
  '), og velg': '), and select',
  'på tvungen KID.': 'for forced KID.',
  'Prisnivå hos Nordea:': 'Pricing at Nordea:',
  'Publisert standardpris for OCR ligger normalt rundt 600 kr i etablering, 90 kr/mnd og 2,50 kr per KID-transaksjon, i tillegg til vanlig Nordea Business-abonnement.':
    'Published standard OCR pricing is typically around 600 kr setup, 90 kr/month, and 2.50 kr per KID transaction, on top of your Nordea Business subscription.',
  'Handelsbanken og Danske Bank': 'Handelsbanken and Danske Bank',
  'Nettbedrift · District': 'Nettbedrift · District',
  'Handelsbanken:': 'Handelsbanken:',
  Nettbedrift: 'Nettbedrift',
  'med administratorrettigheter og åpne': 'with administrator permissions and open',
  'Administrasjon → OCR Bestilling': 'Administrasjon → OCR Bestilling',
  '. Velg mottakerkonto, oppgi': '. Select the receiving account, enter',
  'som økonomisystem, velg levering via Nettbedrift (unngå egen sFTP-avtale),':
    'as accounting system, choose delivery via Nettbedrift (skip separate sFTP contracts),',
  ', ønsket KID-lengde og': ', desired KID length, and',
  'på tvungen KID. Avtalen er som regel klar neste virkedag.':
    'for forced KID. The agreement is typically active the next business day.',
  'Danske Bank:': 'Danske Bank:',
  'Logg inn i bedriftsnettbanken': 'Sign in to the business online bank',
  District: 'District',
  'og se under': 'and look under',
  Marketplace: 'Marketplace',
  'Innstillinger / Avtaler': 'Settings / Agreements',
  ', eller kontakt Danske Bank Bedrift via meldingsinnboksen i District for å opprette OCR-avtale. Be om standard OCR-avtale uten dyr API- eller SFTP-pakke (som ellers kan koste 3 000–4 000 kr i etablering), med':
    ', or message Danske Bank Business inside District to request an OCR agreement. Ask for a standard OCR agreement without a paid API or SFTP package (which can otherwise cost 3,000–4,000 kr to set up), with',
  'som system,': 'as your system,',
  ', fast KID-lengde og': ', fixed KID length, and',
  'BN Bank, Cultura Bank, Landkreditt Bank og Sparebanken Norge':
    'BN Bank, Cultura Bank, Landkreditt Bank, and Sparebanken Norge',
  'Standard Nets OCR-giro og camt.054': 'Standard Nets OCR Giro and camt.054',
  'Alle fire er norske banker som tilbyr standard Nets':
    'All four are Norwegian banks offering standard Nets',
  'OCR-giro': 'OCR Giro',
  '(og hos flere også': '(and several also offer',
  'Innbetaling Total': 'Innbetaling Total',
  '). Bestilling gjøres i bedriftsnettbanken eller ved å sende inn avtaleskjema til bankens bedriftsservice, signert av daglig leder eller person med signaturrett.':
    '). Order through business online banking or by submitting the signed OCR form to business customer service (signed by the CEO or an authorized signatory).',
  'Oppgi mottakerkonto,': 'Specify the receiving account,',
  'som regnskapssystem («Annet»), fillevering via nettbank,':
    'as accounting system ("Other"), file delivery via online banking,',
  ', ønsket KID-lengde (helst en fast lengde som':
    ', desired KID length (ideally one fixed length such as',
  ') og at betalinger uten KID fortsatt skal tillates.':
    '), and that payments without KID must remain allowed.',
  'Cultura Bank:': 'Cultura Bank:',
  'Publisert pris for OCR-giro ligger rundt 500 kr i etablering og 80 kr/mnd per avtale.':
    'Published OCR Giro pricing is around 500 kr setup and 80 kr/month per agreement.',
  'Landkreditt Bank:': 'Landkreditt Bank:',
  'Tilbyr både vanlig OCR-giro via Nets og': 'Offers both standard OCR Giro via Nets and',
  '). Ved ny OCR-avtale kan banken og Nets be om en kort godkjenningstest før oppstart.':
    '). On a new OCR agreement, the bank and Nets may run a quick test before activation.',
  'BN Bank og Sparebanken Norge:': 'BN Bank and Sparebanken Norge:',
  'Kontakt bedriftsavdelingen eller bruk avtaleskjemaet i nettbank bedrift; be om vanlig nettbanklevering uten egen SFTP-etablering (som ellers kan være svært kostbar).':
    'Contact business support or use the form in business online banking; request regular online-bank file delivery without paid SFTP setup (which can otherwise be very expensive).',
  'Krever Standard/Avansert · forbehold om partnerkobling':
    'Requires Standard/Advanced plan · partner integration caveat',
  'Folio (med konto gjennom Sparebanken Norge) tilbyr KID/OCR kun på abonnementene':
    'Folio (banking via Sparebanken Norge) only offers KID/OCR on its',
  '(0 kr etablering, 2,25 kr per mottatt KID-betaling).':
    'plans (0 kr setup, 2.25 kr per incoming KID payment).',
  'Viktig forbehold for Myntos-brukere:': 'Important caveat for Myntos users:',
  'Folios egen KID/OCR-aktivering er bygget rundt direkteintegrerte regnskapspartnere (som Fiken og Tripletex) og krever normalt en støttet partnerkobling for å aktivere full OCR-fillevering. Ta kontakt med Folio før du oppgraderer for å avklare om de kan aktivere frittstående OCR på kontoen din. Hvis ikke, lar du OCR stå av på Folio-kontoen i Myntos og lar kundene betale med fakturanummer i meldingsfeltet, eller bruker en annen norsk bedriftskonto til KID-fakturaer.':
    'Folio KID/OCR activation is built closely around direct accounting partners (such as Fiken and Tripletex) and normally requires a supported partner connection for full OCR file delivery. Contact Folio before upgrading to confirm whether standalone OCR can be enabled on your account. If not, leave OCR turned off on your Folio account in Myntos and let customers pay using the invoice number in the message field, or use another Norwegian business bank account for KID invoices.',
  'Banker uten norsk OCR/KID (Lunar Business, Wise, Revolut m.fl.)':
    'Banks without Norwegian OCR/KID (Lunar Business, Wise, Revolut, etc.)',
  'Ingen norsk OCR-avtale · fakturer uten KID':
    'No Norwegian OCR agreement · invoice without KID',
  'Utenlandske banker og e-pengeforetak som':
    'Foreign banks and e-money institutions such as',
  Wise: 'Wise',
  Revolut: 'Revolut',
  'er ikke koblet til norsk Nets OCR-giro og kan ikke motta norske KID-betalinger.':
    'are not connected to Norwegian Nets OCR Giro and cannot receive Norwegian KID payments.',
  'Bruker du en slik konto, skal du': 'If you use an account with one of these providers,',
  'la «Kontoen har OCR-avtale (KID) i banken» stå avslått':
    'leave "Account has an OCR (KID) agreement with the bank" turned off',
  'i Myntos og sende fakturaer uten KID. Kundene betaler da med fakturanummeret i vanlig betalingsmelding, og du avstemmer innbetalingene manuelt under':
    'in Myntos and send invoices without KID. Customers then pay with the invoice number in the regular payment message field, and you reconcile payments under',
  '. Se': '. See',
  'for oversikt over hvilke banker som støtter KID/OCR.':
    'for an overview of which banks support KID/OCR.',
  'Slik skrur du på KID i Myntos når banken har bekreftet':
    'How to turn on KID in Myntos once your bank confirms',
  'Vent på bekreftelse fra banken': 'Wait for confirmation from your bank',
  'Det tar normalt 1 til 5 virkedager før banken har registrert avtalen hos Mastercard Payment Services (tidligere Nets). Ikke slå på KID i Myntos før banken har bekreftet at avtalen er aktiv, ellers blir kundenes KID-betalinger avvist.':
    'It normally takes 1 to 5 business days for the bank to register your agreement with Mastercard Payment Services (formerly Nets). Do not enable KID in Myntos until your bank confirms activation, or customer KID payments will be rejected.',
  'Slå på OCR på riktig bankkonto i Myntos':
    'Enable OCR on the right bank account in Myntos',
  'Åpne «KID-innstillinger» rett over på denne siden, under Faktura (Avansert eller Innstillinger), under Betalinger, eller under Innstillinger for selskapet → Tilpasning, og kryss av for «Kontoen har OCR-avtale (KID) i banken».':
    'Open "KID settings" right above on this page, under Invoices (Advanced or Settings), under Payments, or under Company settings → Customisation, and tick "Account has an OCR (KID) agreement with the bank".',
  'Still inn stil, lengde og modulus likt som i banken':
    'Match style, length, and modulus to your bank agreement',
  'Velg samme KID-stil («Dato + fakturanummer», «År + fakturanummer», «Kun fakturanummer» eller «Unik KID (uten mønster)»), KID-lengde («Automatisk (variabel lengde)» eller samme faste sifferlengde som i banken) og «Modulus (kontrollsiffer)» (Modulus 10 eller Modulus 11). Sjekk forhåndsvisningen og trykk «Lagre KID-innstillinger».':
    'Pick the same KID style ("Date + invoice number", "Year + invoice number", "Invoice number only", or "Unique KID (no pattern)"), KID length ("Automatic (variable length)" or the exact fixed digit count registered in your bank), and "Modulus (check digit)" (Modulus 10 or Modulus 11). Check the live preview and press "Save KID settings".',
  'Unik KID uten mønster (standard og anbefalt)': 'Unique KID without pattern (default and recommended)',
  '«Unik KID (uten mønster)», fast': '"Unique KID (no pattern)", fixed',
  'siffer (8–25), Modulus 10': 'digits (8–25), Modulus 10',
  '(eksempel, 10 siffer)': '(sample, 10 digits)',
  '(ny unik KID per faktura)': '(new unique KID per invoice)',
  'Standard i Myntos og den vanligste lengden i norske banker. Røper ikke fakturanummer, dato eller volum, og krever aldri endring i bankavtalen.':
    'Default in Myntos and the most common length in Norwegian banks. Does not reveal invoice number, date, or volume, and never requires bank agreement changes.',
  'Send en testbetaling og følg opp innbetalingene':
    'Send a test payment and follow up incoming payments',
  'På nye fakturaer under Faktura krysses «Bruk KID på fakturaen» nå av automatisk. Betal gjerne 1 kr til deg selv fra en annen bank med den genererte KID-en for å se at den går rett gjennom. Innkommende KID-betalinger fanges opp automatisk ved PSD2-bankkobling under Bankavstemming, eller ved gratis filimport (OCR / camt.054) under Betalinger.':
    'On new invoices under Invoices, "Use KID on the invoice" is now ticked automatically. Consider paying 1 kr to yourself from another bank using a generated KID to verify it goes through cleanly. Incoming KID payments are picked up automatically via PSD2 bank sync under Bank reconciliation, or via free file upload (OCR / camt.054) under Payments.',
  'Trenger du å importere OCR-filer manuelt?': 'Need to import OCR files manually?',
  'under fanen': 'under the tab',
  '«OCR og camt.054»': '"OCR and camt.054"',
  'laster du opp': 'you can upload',
  '-filer fra nettbanken helt gratis (0 kr) og bokfører alle matchede kundefakturaer med ett klikk. Har du betalt plan med live PSD2-bankkobling, henter Myntos innkommende transaksjoner med KID rett inn i':
    'files downloaded from online banking for free (0 kr) and post all matched customer invoices in one click. On a paid plan with live PSD2 bank sync, Myntos pulls incoming KID transactions straight into',
  'Vanlige spørsmål om KID og OCR': 'Frequently asked questions about KID and OCR',
  'Hvorfor blir betalinger med KID avvist når kontoen ikke har OCR-avtale?':
    'Why are KID payments rejected when the account has no OCR agreement?',
  'Når en kunde taster inn KID i nettbanken, slår kjøpers bank opp mottakerkontoen i Nets-registeret for OCR. Finnes det ingen aktiv OCR-avtale på kontoen, eller stemmer ikke lengden eller kontrollsifferet, stopper banken betalingen med feilmelding som INVALID_OCR.':
    'When a customer enters a KID in online banking, the buyer bank checks the receiving account in the Nets OCR registry. If no active OCR agreement exists, or the length or check digit disagrees, the bank rejects the payment with an error such as INVALID_OCR.',
  'Må jeg kjøpe bankintegrasjon (API eller SFTP) for å bruke KID i Myntos?':
    'Do I need to buy a bank ERP integration (API or SFTP) to use KID in Myntos?',
  'Nei. Velg levering av OCR-filer via nettbank når du bestiller avtalen. Myntos leser innkommende KID-referanser automatisk via PSD2-bankkobling (på betalt plan), og du kan alltid laste ned OCR- eller camt.054-filer fra nettbanken og importere dem gratis (0 kr) under Betalinger i Myntos.':
    'No. Choose OCR file delivery via online banking when ordering. Myntos reads incoming KID references automatically via live PSD2 bank sync (on paid plans), and you can always download OCR or camt.054 files from online banking and import them for free (0 kr) under Payments in Myntos.',
  'Hva skal jeg velge når banken spør om regnskapssystem eller ERP?':
    'What should I pick when the bank asks for my accounting system or ERP?',
  'Velg «Annet ERP» eller «Annet regnskapssystem» og skriv Myntos manuelt. Ikke velg direkte levering til ERP hvis banken ber om en Nets Datasentral KundeenhetID eller legger på en egen SFTP-pakke.':
    'Choose "Annet ERP" (Other ERP) or "Annet regnskapssystem" (Other accounting system) and type Myntos manually. Do not choose direct ERP delivery if the bank asks for a Nets Datasentral KundeenhetID or adds a separate SFTP package.',
  'Bør jeg svare Ja eller Nei på «Må alle betalinger ha KID?»?':
    'Should I answer Yes or No to "Require KID on all payments?"',
  'Svar alltid Nei. Hvis tvungen KID slås på, avviser banken alle vanlige overføringer uten KID til kontoen, inkludert refusjoner, utbetalinger og kunder som glemmer KID.':
    'Always answer No. If forced KID is turned on, the bank rejects all ordinary transfers without KID to that account, including refunds, payouts, and customers who forget the KID.',
  'Hvilken KID-lengde bør jeg velge i banken?': 'Which KID length should I choose in my bank?',
  'Vi anbefaler standardoppsettet i Myntos: «Unik KID (uten mønster)» med fast 10 siffer og Modulus 10 (den vanligste KID-lengden i Norge). Da fyller du bare inn 10 i KID 1 lengde i banken, slipper fremtidige endringer og røper ikke fakturanummer eller volum. Du kan også velge fast 10 siffer med «År + fakturanummer» eller «Kun fakturanummer», eller 12 eller 15 siffer med «Dato + fakturanummer».':
    'We recommend the Myntos default: "Unique KID (no pattern)" with a fixed 10 digits and Modulus 10 (the most common KID length in Norway). You simply enter 10 in KID 1 length at your bank, avoid future changes, and avoid revealing invoice numbers or volume. You can also choose fixed 10 digits with "Year + invoice number" or "Invoice number only", or 12 or 15 digits with "Date + invoice number".',
  'Klar til å aktivere KID på bankkontoen?': 'Ready to enable KID on your bank account?',
  'Åpne Innstillinger for selskapet for å skru på OCR-avtale, velge KID-lengde og se forhåndsvisning av KID før du utsteder neste faktura.':
    'Open Company settings to turn on your OCR agreement, pick a KID length, and preview KID numbers before issuing your next invoice.',
  'Til bankkontoer': 'Go to bank accounts',
  'Til KID-innstillinger': 'Go to KID settings',
  'Til Faktura': 'Go to Invoices',
  'Fakturer med KID gratis i Myntos': 'Invoice with KID for free in Myntos',
  'Myntos koster 0 kr for alltid, med støtte for KID, EHF, gratis import av OCR- og camt.054-filer og full bokføring for AS og ENK.':
    'Myntos is 0 kr forever, supporting KID, EHF e-invoicing, free OCR and camt.054 file import, and full Norwegian bookkeeping for AS and ENK.',
  'Se bankpriser': 'Compare bank prices',
};

const bundle: TranslationBundle = { exact: EXACT };
export default bundle;
