/**
 * English translation bundle for `/sammenlign/*` (competitor comparison pages).
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { PUBLIC_SHARED_EXACT } from "./public_shared";
import { GEO_DATE_PATTERNS, KR_AMOUNT_PATTERN } from './public_helpers';

const EXACT: Record<string, string> = {
  ...PUBLIC_SHARED_EXACT,
  "Veiledning og støtte": "Guidance and support",
  "E-post (kontakt@myntos.no), innebygd sidehjelp og KI-chat, pluss åpen LLM-dokumentasjon (llms.txt og MCP) for ChatGPT, Claude og Gemini": "Email (kontakt@myntos.no), built-in page help and AI chat, plus open LLM documentation (llms.txt and MCP) for ChatGPT, Claude, and Gemini",
  "Hjelpesenter og e-post; chat og telefon i Smart-pakken": "Help center and email; chat and phone in the Smart plan",
  "Innebygd sidehjelp, Kontohjelp og test-verifisert LLM-dokumentasjon (llms.txt, hjelpeartikler og MCP) som gjør at både innebygd KI og ChatGPT, Claude eller Gemini kan programmet i detalj": "Built-in page help, Account Lookup, and CI-verified LLM documentation (llms.txt, help articles, and MCP) so both built-in AI and ChatGPT, Claude, or Gemini know the program in detail",
  "E-post (kontakt@myntos.no), innebygd sidehjelp og KI-chat, pluss åpen LLM-dokumentasjon (llms.txt og MCP) for ChatGPT, Claude og Gemini (ikke telefonsupport)": "Email (kontakt@myntos.no), built-in page help and AI chat, plus open LLM documentation (llms.txt and MCP) for ChatGPT, Claude, and Gemini (no phone support)",
  "Egen kundestøtte på e-post og veiledning i programmet": "Dedicated email support and in-app guidance",
  "ReAI: gratis fakturagenerator og funksjoner": "ReAI: free invoice generator and features",
  "Kundeservice på chat, telefon og e-post, samt stort hjelpesenter": "Customer support via chat, phone, and email, plus an extensive help center",
  // ===========================================================================
  // /sammenlign/, /sammenlign/fiken/, /sammenlign/tripletex/: Comparisons
  // ===========================================================================
  Sammenlign: 'Compare',
  'Myntos eller Fiken?': 'Myntos or Fiken?',
  'Regnskapet er gratis for alltid, også lønn med a-melding, timer, prosjekter, reiseregning, skattemelding (AS og ENK), aksjonærregisteroppgave, årsregnskap og alt som kommer senere':
    'The accounting program is free forever, including payroll with a-melding, time tracking, projects, expense claims, tax returns (AS and ENK), Shareholder Register Return, annual accounts, and everything added later',
  'Offentlig kildekode: du kan lese hvordan tallene blir til, og drifte Myntos selv':
    'Public source code: you can read how every number is calculated, and self-host Myntos',
  'KI-en som leser bilagene, er med uten tillegg, kjører i EØS, lagrer ingenting og kan slås av for hele selskapet':
    'The AI that reads your vouchers is included at no extra cost, runs in the EEA, stores nothing, and can be switched off for the entire company',
  'Hele API-et uten tillegg i prisen, også for ChatGPT, Claude eller en modell du kjører selv':
    'The full API at no extra cost, including for ChatGPT, Claude, or a model you self-host',
  'Direkte nettbutikk-, betalings- og kassasystemkoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og signert webhook) er inkludert til 0 kr':
    'Live webshop, payment, and POS connectors (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, and signed webhook) are included at NOK 0',
  'Myntos eller Tripletex?': 'Myntos or Tripletex?',
  'Sammenlign Myntos med Fiken og Tripletex | Myntos':
    'Compare Myntos with Fiken and Tripletex | Myntos',
  'Myntos ved siden av de andre': 'Myntos side by side with the rest',
  'Ett abonnement til 219 kr i måneden, med tillegg for bank, lønn og årsoppgjør.':
    'One subscription at NOK 219 per month, with add-ons for bank sync, payroll, and year-end closing.',
  'Pakker fra 199 til 649 kr i måneden, 500 bilag i året, og pris per transaksjon.':
    'Tiers from NOK 199 to 649 per month, 500 vouchers per year, plus per-transaction fees.',
  'Det som er likt i alle sammenligningene': 'What stays the same across every comparison',
  'Full oversikt over hva Myntos dekker i dag, står på':
    'A full overview of what Myntos covers today is on',
  '. Prisene er kontrollert 22. oktober 2026.': '. Prices were verified on 22 October 2026.',
  'Ta med deg regnskapet': 'Bring your books with you',
  'Alle norske regnskapsprogrammer gir deg regnskapet som SAF-T. Guidene viser hvor knappen er i hvert av dem.':
    'Every Norwegian accounting program lets you export your books as SAF-T. Our guides show where the button is in each one.',

  // /sammenlign/fiken/
  'Fiken priser (2027): 4 218 kr/år for AS mot 0 kr | Myntos':
    'Fiken pricing (2027): NOK 4,218/yr for AS vs. NOK 0 | Myntos',
  'Fiken og Myntos er laget for de samme selskapene: små bedrifter som fører regnskapet selv. Her er forskjellene, med prisene fra Fikens egen prisside og en åpen oversikt over begrensninger, så du kan velge med åpne øyne.':
    "Fiken and Myntos are built for the same companies: small businesses that keep their own books. Here are the differences, with prices from Fiken's own pricing page and an open overview of limitations, so you can choose with open eyes.",
  'Hva det koster': 'What it costs',
  'Priser i Myntos og Fiken': 'Pricing in Myntos and Fiken',
  'Fiken, eks. mva': 'Fiken, excl. VAT',
  Abonnement: 'Subscription',
  '0 kr, for alltid': 'NOK 0, forever',
  '219 kr/mnd, ingen bindingstid': 'NOK 219/mo, no lock-in',
  Prøveperiode: 'Trial period',
  'Trengs ikke': 'Not needed',
  '30 dager gratis': '30 days free',
  Brukere: 'Users',
  'Så mange du vil, 0 kr': 'Unlimited, NOK 0',
  'Skattemelding og årsoppgjør for aksjeselskap': 'Tax return and year-end for limited companies (AS)',
  '0 kr, med årsregnskap og aksjonærregisteroppgave':
    'NOK 0, including annual accounts and Shareholder Register Return',
  '1 590 kr/år, med årsregnskap og aksjonærregisteroppgave':
    'NOK 1,590/yr, including annual accounts and Shareholder Register Return',
  'Skattemelding for enkeltpersonforetak': 'Tax return for sole proprietorships (ENK)',
  '1 290 kr/år': 'NOK 1,290/yr',
  'camt.053/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd':
    'camt.053/pain.001 (NOK 0) or live PSD2 from NOK 49/mo',
  'camt.053/OCR/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd (utgående betaling 2,50 kr, lønn 5,00 kr, utland 0 kr)':
    'camt.053/OCR/pain.001 (NOK 0) or live PSD2 from NOK 49/mo (outgoing payment NOK 2.50, payroll NOK 5.00, international NOK 0)',
  'Bankkobling, 69 kr/mnd': 'Bank connection, NOK 69/mo',
  'KID på fakturaen': 'KID on invoices',
  '69 kr/mnd': 'NOK 69/mo',
  'EHF (sende og motta)': 'EHF (send and receive)',
  'Inkludert, 0 kr': 'Included, NOK 0',
  Inkludert: 'Included',
  'Inkludert, 0 kr (uansett antall ansatte)': 'Included, NOK 0 (any number of employees)',
  '69 kr per bruker/mnd': 'NOK 69 per user/mo',
  'API og egne integrasjoner': 'API and custom integrations',
  '0 kr: REST-API, KI-assistenter og nettbutikk-/kassekoblinger (Shopify, WooCommerce, Stripe, Vipps, Klarna, Zettle, SumUp)':
    'NOK 0: REST API, AI assistants, and webshop/POS connectors (Shopify, WooCommerce, Stripe, Vipps, Klarna, Zettle, SumUp)',
  '99 kr/mnd': 'NOK 99/mo',
  'Et aksjeselskap uten ansatte som leverer skattemeldingen fra Fiken, betaler 4 218 kr i året (219 kr × 12 + 1 590 kr), og 5 046 kr med bankkobling. Med en ansatt på lønn kommer 828 kr i året i tillegg. Alle Fikens priser er uten mva.':
    'A limited company (AS) with no employees filing its tax return from Fiken pays NOK 4,218 per year (NOK 219 × 12 + NOK 1,590), and NOK 5,046 with bank sync. With one employee on payroll, another NOK 828 per year is added. All Fiken prices are excl. VAT.',
  'I Myntos koster kjerneregnskapet 0 kr (med camt.053/OCR/pain.001, nettbutikk- og kassekoblinger, lønn, a-melding, timelister, prosjekter, reiseregninger, HR, skattemelding for AS og ENK, RF-1086 og årsregnskap RR-0002), eller 588 kr/år eks. mva (KI Start, 49 kr/mnd) hvis du ønsker direkte PSD2-bankkobling.':
    'In Myntos, core accounting costs NOK 0 (with camt.053/OCR/pain.001, webshop and POS connectors, payroll, A-melding, timesheets, projects, travel expenses, HR, tax returns for AS and ENK, RF-1086, and annual accounts RR-0002), or NOK 588/yr excl. VAT (AI Start, NOK 49/mo) if you want live PSD2 bank integration.',
  'Direkte bankavtale per bank uten 180-dagers PSD2-samtykke, samt B2C eFaktura og AvtaleGiro (begge planlagt tidlig i 2027 i Myntos)':
    'Direct per-bank agreements without 180-day PSD2 consent renewal, plus B2C eFaktura and AvtaleGiro (both planned for early 2027 in Myntos)',
  'Egen mobilapp i appbutikkene for bilag og timeføring (Myntos er en nettapp som virker i mobilnettleseren)':
    'Dedicated mobile app in the app stores for receipts and time tracking (Myntos is a web app that works in mobile browsers)',
  'Lengre fartstid i markedet og et bredere utvalg bransjespesifikke tredjepartsintegrasjoner':
    'Longer track record in the market and a wider selection of industry-specific third-party integrations',
  'Det som er annerledes i Myntos': 'What is different in Myntos',
  'Lønn med a-melding, timelister, prosjekter, reiseregninger, HR og KID på faktura er inkludert til 0 kr, uten månedspris per ansatt eller tilleggspakker':
    'Payroll with a-melding, timesheets, projects, travel expenses, HR, and KID on invoices are included at NOK 0, with no monthly per-employee fee or add-on packages',
  'Hva passer for deg?': 'Which one fits you?',
  'Myntos passer hvis': 'Myntos is a good fit if',
  'du driver aksjeselskap eller enkeltpersonforetak og vil ha regnskap, lønn med a-melding, timer, prosjekter og reiseregning til 0 kr':
    'you run a limited company (AS) or sole proprietorship (ENK) and want accounting, payroll with a-melding, time tracking, projects, and travel expenses at NOK 0',
  'du vil levere skattemelding (AS eller ENK), aksjonærregisteroppgave og årsregnskap uten å betale for det':
    'you want to file tax returns (AS or ENK), Shareholder Register Return, and annual accounts without paying extra for it',
  'du vil kunne lese koden som fører regnskapet ditt, eller drifte det selv':
    'you want to be able to inspect the code that keeps your books, or self-host it',
  'du vil bruke hele API-et eller din egen KI-assistent i regnskapet uten et tillegg i prisen':
    'you want to use the full API or your own AI assistant with your books at no extra charge',
  'Fiken passer bedre hvis': 'Fiken is a better fit if',
  'du ønsker B2C eFaktura, AvtaleGiro eller et bredere utvalg norske bransjeintegrasjoner ut av boksen':
    'you want B2C eFaktura, AvtaleGiro, or a wider range of Norwegian industry integrations out of the box',
  'du foretrekker en egen mobilapp og et etablert økosystem av tredjepartsintegrasjoner':
    'you prefer a native mobile app and an established ecosystem of third-party integrations',
  'Hele oversikten over hva Myntos gjør i dag, står på':
    'The full overview of what Myntos does today is on',
  'Fiken gir deg regnskapet som SAF-T-filer, en per år. Last dem opp i Myntos, så kommer kontoene, kundene og leverandørene, inngående balanse og bilagene med, også for tidligere år.':
    'Fiken exports your books as SAF-T files, one per year. Upload them to Myntos and your accounts, customers and suppliers, opening balances, and vouchers come along too, including prior years.',
  'Se flytteguiden for Fiken': 'See the migration guide for Fiken',
  ', med menyveiene og det du bør laste ned før du sier opp.':
    ', with the menu paths and what you should download before cancelling.',
  'Prisene er hentet fra Fiken sine egne sider 22. oktober 2026. Priser endrer seg, så sjekk kildene før du bestemmer deg: de er alltid ferskere enn vi er.':
    'Prices were taken from Fiken\'s own pages on 22 October 2026. Prices change, so check the sources before deciding: they are always more up to date than we are.',
  'Fiken: priser': 'Fiken: pricing',
  'Skatteetaten: aksjonærregisteroppgaven sendes fra et sluttbrukersystem fra juni 2026':
    'Skatteetaten: Shareholder Register Return submitted from end-user systems starting June 2026',
  'Revisorforeningen: e-faktura mellom bedrifter fra 1. januar 2027':
    'Revisorforeningen: B2B e-invoicing requirement from 1 January 2027',
  'Andre sammenligninger': 'Other comparisons',
  'Prøv Myntos ved siden av Fiken': 'Try Myntos alongside Fiken',
  'Gratis for alltid, uten betalingsopplysninger. Last opp SAF-T-filene fra Fiken, så ser du ditt eget regnskap i Myntos før du sier opp noe.':
    'Free forever, no payment details required. Upload your SAF-T files from Fiken to see your own books in Myntos before cancelling anything.',

  // /sammenlign/tripletex/
  'Myntos eller Tripletex? Pris og funksjoner sammenlignet | Myntos':
    'Myntos or Tripletex? Pricing and features compared | Myntos',
  'Tripletex har pakker med lønn, prosjekt, lager og egne bransjeløsninger. Myntos er laget for bedrifter som vil ha fullt regnskap til 0 kr. Her er forskjellene, med prisene fra Tripletex sine egne sider og en åpen oversikt over begrensninger.':
    "Tripletex offers tiered packages with payroll, projects, inventory, and industry solutions. Myntos is built for businesses that want full accounting for NOK 0. Here are the differences, with prices from Tripletex's own pages and an open overview of limitations.",
  'Priser i Myntos og Tripletex': 'Pricing in Myntos and Tripletex',
  'Tripletex, eks. mva': 'Tripletex, excl. VAT',
  'Basis fra 199 kr/mnd, Smart fra 299, Pro fra 479, Komplett fra 649':
    'Basis from NOK 199/mo, Smart from 299, Pro from 479, Komplett from 649',
  'Så mange du vil': 'Unlimited',
  '500 i året inkludert, deretter fra 210 kr/mnd': '500 per year included, then from NOK 210/mo',
  'Årsoppgjøret, 990 kr/år, med årsregnskap og aksjonærregisteroppgave':
    'Year-end module, NOK 990/yr, with annual accounts and Shareholder Register Return',
  'Med i årsoppgjøret, 990 kr/år': 'Included in year-end module, NOK 990/yr',
  'Bankintegrasjon 49 kr/mnd, og 4 kr per betaling fra programmet':
    'Bank integration NOK 49/mo, plus NOK 4 per payment made from the program',
  'Innbetaling med KID': 'Incoming payments with KID',
  'KID på fakturaen, 0 kr': 'KID on invoices, NOK 0',
  '4 kr per innbetaling': 'NOK 4 per incoming payment',
  '4 kr per EHF, sendt eller mottatt': 'NOK 4 per EHF, sent or received',
  'En bruker med i Pro og Komplett, ellers 65 kr per bruker/mnd':
    'One user included in Pro and Komplett, otherwise NOK 65 per user/mo',
  '129 kr/mnd, med i Pro og Komplett': 'NOK 129/mo, included in Pro and Komplett',
  'Et aksjeselskap uten ansatte på Basis, med årsoppgjøret, betaler 3 378 kr i året (199 kr × 12 + 990 kr), og 3 966 kr med bankintegrasjon, før transaksjonspriser, lønn (65 kr per bruker/mnd) og bilag utover 500. Alle Tripletex sine priser er uten mva.':
    'A limited company (AS) with no employees on Basis, with the year-end module, pays NOK 3,378 per year (NOK 199 × 12 + NOK 990), and NOK 3,966 with bank integration, before transaction fees, payroll (NOK 65 per user/mo), and vouchers beyond 500. All Tripletex prices are excl. VAT.',
  'I Myntos koster kjerneregnskapet 0 kr (inkludert lønn med a-melding, timer, prosjekter, reiseregninger, lager, attestering, nettbutikk- og kassekoblinger, skattemelding for AS og ENK, RF-1086 og årsregnskap RR-0002), eller 588 kr/år eks. mva (KI Start, 49 kr/mnd) hvis du ønsker direkte PSD2-bankkobling (utgående betalinger 2,50 kr innenlands, 5,00 kr lønn, 0 kr utland).':
    'In Myntos, core accounting costs NOK 0 (including payroll with A-melding, time tracking, projects, travel expenses, inventory, purchase approvals, webshop and POS connectors, tax returns for AS and ENK, RF-1086, and annual accounts RR-0002), or NOK 588/yr excl. VAT (AI Start, NOK 49/mo) if you want live PSD2 bank integration (outgoing payments NOK 2.50 domestic, NOK 5.00 domestic salary, NOK 0 international).',
  'Utsendelse av B2C eFaktura og AvtaleGiro (begge planlagt tidlig i 2027 i Myntos) samt fysisk brevpost (planlagt i løpet av 2027)':
    'Delivery of B2C eFaktura and AvtaleGiro (both planned for early 2027 in Myntos) as well as physical postal mail (planned in 2027)',
  'Egen mobilapp i appbutikkene for timeføring, utlegg og godkjenning':
    'Dedicated mobile app in the app stores for time tracking, expense claims, and approvals',
  'Spesialiserte bransjeløsninger (f.eks. elektro og VVS) og et stort økosystem av ferdige partnerintegrasjoner':
    'Specialised industry solutions (e.g. electrical and plumbing) and a large ecosystem of off-the-shelf partner integrations',
  'Ingen grense for antall bilag, 0 kr på EHF og KID-innbetalinger og ingen tillegg per ansatt på lønn (kun 2,50 kr/5,00 kr ved valgfrie direkte PSD2-betalinger)':
    'No voucher cap, NOK 0 on EHF and KID incoming payments, and no per-employee payroll surcharge (only NOK 2.50/NOK 5.00 on optional direct PSD2 payments)',
  'Lønn med a-melding, timelister, prosjekter, reiseregninger, lager og attestering er med i samme 0 kr-løsning':
    'Payroll with a-melding, timesheets, projects, travel expenses, inventory, and purchase approvals are included in the same NOK 0 solution',
  'du vil ha regnskap, lønn med a-melding, timer, prosjekter, reiseregning, lager og attestering samlet til 0 kr':
    'you want accounting, payroll with a-melding, time tracking, projects, travel expenses, inventory, and purchase approvals together at NOK 0',
  'du vil levere skattemelding (AS eller ENK), aksjonærregisteroppgave og årsregnskap uten å betale for årsoppgjøret':
    'you want to file tax returns (AS or ENK), Shareholder Register Return, and annual accounts without paying for a year-end module',
  'du vil slippe å følge med på bilagsgrenser, pakkenivåer og transaksjonspriser':
    'you want to avoid tracking voucher limits, package tiers, and per-transaction fees',
  'Tripletex passer bedre hvis': 'Tripletex is a better fit if',
  'du trenger bransjespesifikke moduler for eksempelvis elektro eller VVS':
    'you need industry-specific modules such as electrical or plumbing',
  'du er avhengig av ferdige partnerintegrasjoner, B2C eFaktura eller en egen mobilapp fra Tripletex':
    "you rely on off-the-shelf partner integrations, B2C eFaktura, or Tripletex's native mobile app",
  'Tripletex gir deg regnskapet som SAF-T-filer, en per år. Last dem opp i Myntos, så kommer kontoene, kundene og leverandørene, inngående balanse og bilagene med, også for tidligere år.':
    'Tripletex exports your books as SAF-T files, one per year. Upload them to Myntos and your accounts, customers and suppliers, opening balances, and vouchers come along too, including prior years.',
  'Se flytteguiden for Tripletex': 'See the migration guide for Tripletex',
  'Prisene er hentet fra Tripletex sine egne sider 22. oktober 2026. Priser endrer seg, så sjekk kildene før du bestemmer deg: de er alltid ferskere enn vi er.':
    'Prices were taken from Tripletex\'s own pages on 22 October 2026. Prices change, so check the sources before deciding: they are always more up to date than we are.',
  'Tripletex: priser': 'Tripletex: pricing',
  'Tripletex: transaksjonspriser': 'Tripletex: transaction fees',
  'Tripletex: årsoppgjør': 'Tripletex: year-end closing',
  'Prøv Myntos ved siden av Tripletex': 'Try Myntos alongside Tripletex',
  'Gratis for alltid, uten betalingsopplysninger. Last opp SAF-T-filene fra Tripletex, så ser du ditt eget regnskap i Myntos før du sier opp noe.':
    'Free forever, no payment details required. Upload your SAF-T files from Tripletex to see your own books in Myntos before cancelling anything.',

  // ===========================================================================
  // /sammenlign/*: Expanded comparisons (Conta, PowerOffice Go, eAccounting, Gratisregnskap.no)
  // ===========================================================================
  'Sammenlign Myntos med andre regnskapsprogrammer | Myntos':
    'Compare Myntos with other accounting programs | Myntos',
  'oversikt over gratis regnskapsprogrammer i Norge':
    'overview of free accounting programs in Norway',
  '. Prisene er kontrollert 14. desember 2026.': '. Prices were verified on 14 December 2026.',
  '5 kr per faktura, sendt eller mottatt': 'NOK 5 per invoice, sent or received',

  // Conta
  'Myntos eller Conta? Pris og funksjoner sammenlignet | Myntos':
    'Myntos or Conta? Pricing and features compared | Myntos',
  'Standard til 209 kr/mnd eller Smart til 339 kr/mnd, med tillegg for bank, lønn og årsoppgjør.':
    'Standard at NOK 209/mo or Smart at NOK 339/mo, with add-ons for bank, payroll, and year-end.',
  'Conta er et populært valg for små bedrifter som vil fakturere og føre regnskap selv. Her er forskjellene mellom Conta og Myntos, med prisene fra Contas egne sider og en åpen oversikt over begrensninger.':
    'Conta is a popular choice for small Norwegian businesses handling invoicing and bookkeeping themselves. Here are the differences between Conta and Myntos, using Conta’s own published prices and an open overview of limitations.',
  'Standard 209 kr/mnd, Smart 339 kr/mnd (ved årlig fakturering)':
    'Standard NOK 209/mo, Smart NOK 339/mo (billed annually)',
  'Ubegrenset inkludert': 'Unlimited included',
  'Skattemelding og årsoppgjør for AS': 'Tax return and year-end for AS',
  '1 499 kr/år (aksjonærregisteroppgave er 0 kr)':
    'NOK 1,499/yr (shareholder register return is NOK 0)',
  'Skattemelding for ENK': 'Tax return for ENK',
  'Bankintegrasjon 79 kr/mnd': 'Bank integration NOK 79/mo',
  'Fra 3,38 kr/stk i Standard; inkludert i Smart':
    'From NOK 3.38/item on Standard; included in Smart',
  'Inkludert i Smart (ikke i Standard)': 'Included in Smart (not in Standard)',
  '49 kr per ansatt/mnd': 'NOK 49 per employee/mo',
  Timeregistrering: 'Time tracking',
  '79 kr per bruker/mnd': 'NOK 79 per user/mo',
  'Et lite aksjeselskap uten ansatte på Conta Standard med årsoppgjør betaler 4 007 kr i året (209 kr × 12 + 1 499 kr), og 4 955 kr med bankintegrasjon. På Smart-pakken med bank og årsoppgjør blir summen 6 515 kr i året, før lønn og timeregistrering. Priser er eks. mva.':
    'A small AS with no employees on Conta Standard plus year-end pays NOK 4,007 a year (NOK 209 × 12 + NOK 1,499), or NOK 4,955 with bank integration. On Smart with bank and year-end the total is NOK 6,515 a year before payroll and time tracking. All prices excl. VAT.',
  'I Myntos koster kjerneregnskapet 0 kr (inkludert EHF, KID, lønn med a-melding, timelister, tilbud, nettbutikk- og kassekoblinger, skattemelding for AS og ENK, RF-1086 og årsregnskap RR-0002), eller 588 kr/år eks. mva (KI Start, 49 kr/mnd) hvis du ønsker direkte PSD2-bankkobling.':
    'In Myntos, core accounting costs NOK 0 (including EHF, KID, payroll with A-melding, timesheets, quotes, webshop and POS connectors, AS and ENK tax returns, RF-1086, and annual accounts RR-0002), or NOK 588/yr excl. VAT (AI Start, NOK 49/mo) if you want live PSD2 bank integration.',
  'Utsendelse av B2C eFaktura (planlagt tidlig i 2027 i Myntos) og fysisk brevpost (planlagt i løpet av 2027)':
    'Delivery of B2C eFaktura (planned for early 2027 in Myntos) and physical postal mail (planned in 2027)',
  'Egen mobilapp i appbutikkene og chat-/telefonsupport i Smart-pakken':
    'Native mobile app in the app stores plus chat and phone support on the Smart plan',
  'Lang fartstid i det norske småbedriftsmarkedet og stort økosystem av tjenester':
    'Long track record in the Norwegian SMB market and broad service ecosystem',
  'Ingen pakkenivåer for å få KID, prosjekter, avdelinger, timelister, tilbud eller ubegrenset antall selskaper på samme konto':
    'No paid tiers to unlock KID, projects, departments, timesheets, quotes, or unlimited companies on one account',
  'Årsoppgjør for både AS og ENK samt lønn og a-melding koster 0 kr':
    'Year-end for both AS and ENK plus payroll and A-melding cost NOK 0',
  'du vil ha regnskap, KID, EHF, lønn, timelister og årsoppgjør (AS eller ENK) til 0 kr for alltid':
    'you want bookkeeping, KID, EHF, payroll, timesheets, and year-end (AS or ENK) for NOK 0 forever',
  'du vil ha offentlig kildekode, åpent API og innebygd KI som kjører i Norge og EU uten modelltrening':
    'you want public source code, an open API, and built-in AI running in Norway and the EU with zero model training',
  'du styrer flere selskaper og vil samle dem gratis på samme konto':
    'you manage multiple companies and want them all together on one free account',
  'du sender B2C eFaktura eller fysisk brevpost til privatkunder':
    'you send B2C eFaktura or physical postal mail to consumer customers',
  'du ønsker telefon- og chatsupport og en ferdig mobilapp fra en etablert aktør':
    'you want phone and chat support plus a native mobile app from an established vendor',
  'Conta: årsoppgjør': 'Conta: year-end',

  // PowerOffice Go
  'Myntos eller PowerOffice Go? Pris og funksjoner | Myntos':
    'Myntos or PowerOffice Go? Pricing and features | Myntos',
  'Fra 425 kr/mnd pluss bilagspriser (eller Mikro/Nano-pakker), sterkt byråøkosystem.':
    'From NOK 425/mo plus per-voucher fees (or Mikro/Nano packages), strong bureau ecosystem.',
  'PowerOffice Go er standardverktøyet hos mange norske regnskapsbyråer og voksende selskaper. Her er forskjellene mot Myntos i prismodell, integrasjoner og årsoppgjør.':
    'PowerOffice Go is the standard platform at many Norwegian accounting bureaus and growing companies. Here is how it differs from Myntos on pricing, integrations, and year-end.',
  Grunnpris: 'Base fee',
  'Ca. 425 kr/mnd + transaksjonspriser (egne Mikro/Nano-pakker for svært små foretak)':
    'Approx. NOK 425/mo + transaction fees (separate Mikro/Nano plans for micro-businesses)',
  'Bilag og faktura': 'Vouchers and invoices',
  'Ubegrenset, 0 kr': 'Unlimited, NOK 0',
  'Stykkpris per bilag og faktura i standardplanen':
    'Per-voucher and per-invoice fees on the standard plan',
  'Bank og AutoPay': 'Bank and AutoPay',
  'camt.053/OCR/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd (2,50 kr innenlands, 5,00 kr lønn, 0 kr utland)':
    'camt.053/OCR/pain.001 (NOK 0) or live PSD2 from NOK 49/mo (NOK 2.50 domestic, NOK 5.00 payroll, NOK 0 international)',
  'Direkte bankkobling og AutoPay inkludert': 'Direct bank feed and AutoPay included',
  'Tilleggsmodul med fastpris og pris per ansatt/lønnskjøring':
    'Add-on module with base fee plus per-employee / payroll-run charge',
  'Årsoppgjør for AS': 'AS year-end',
  '0 kr i dag (skattemelding, RF-1086 og RR-0002)':
    'NOK 0 today (tax return, RF-1086, and RR-0002)',
  'Innebygd årsoppgjør rulles ut desember 2026 / januar 2027 (RF-1086 for 2026 er 0 kr)':
    'Built-in year-end rolling out December 2026 / January 2027 (RF-1086 for 2026 is NOK 0)',
  'API og KI-agenter': 'API and AI agents',
  '0 kr: OpenAPI 3.1, MCP og nettbutikk-/kassekoblinger (Shopify, WooCommerce, Stripe, Vipps, Klarna, Zettle, SumUp)':
    'NOK 0: OpenAPI 3.1, MCP, and webshop/POS connectors (Shopify, WooCommerce, Stripe, Vipps, Klarna, Zettle, SumUp)',
  'Stort partnerøkosystem via integrasjoner': 'Large partner ecosystem via integrations',
  'Med standardplanen (ca. 425 kr/mnd) betaler et selskap over 5 100 kr i året i fast grunnpris eks. mva, før bilagsgebyrer og lønnsmodul. Mindre foretak på Mikro/Nano-pakker ligger lavere, typisk rundt 1 200–2 500 kr/år med bilagstak.':
    'On the standard plan (approx. NOK 425/mo) a company pays over NOK 5,100 per year in fixed base fees excl. VAT before voucher fees and payroll. Smaller firms on Mikro/Nano plans pay less, typically NOK 1,200–2,500/yr with a voucher cap.',
  'I Myntos koster regnskapet, lønn, timelister, byråoversikt, nettbutikk- og kassekoblinger og alle lovpålagte innleveringer 0 kr uansett antall bilag og brukere (eller 588 kr/år eks. mva med KI Start for direkte PSD2-bankkobling).':
    'In Myntos, bookkeeping, payroll, timesheets, bureau workspace, webshop and POS connectors, and all statutory filings cost NOK 0 regardless of voucher count or users (or NOK 588/yr excl. VAT with AI Start for live PSD2 bank integration).',
  'Innebygd AutoPay-remittering med direkte bankavtale og bred støtte for storbedrifter':
    'Built-in AutoPay remittance with direct bank agreements and broad enterprise support',
  'Bransjeledende utbredelse blant norske regnskapsbyråer og svært mange tredjepartsintegrasjoner':
    'Market-leading adoption among Norwegian accounting bureaus and extensive third-party integrations',
  'Moden mobilapp for bilag, utlegg, timer og attestering':
    'Mature mobile app for receipts, expenses, time tracking, and approvals',
  '0 kr uansett bilagsvolum, uten stykkpris per faktura eller bilag':
    'NOK 0 regardless of voucher volume, with no per-invoice or per-voucher fees',
  'Innebygd årsoppgjør for både AS og ENK, pluss offentlig kildekode og eget API uten partneravtale':
    'Built-in year-end for both AS and ENK, plus public source code and open API with no partner contract',
  'du fører regnskapet selv (eller med egen regnskapsfører) og vil slippe faste månedspriser og bilagsgebyrer':
    'you keep your own books (or work with your own accountant) and want to avoid monthly fees and per-voucher charges',
  'du vil levere skattemelding (AS og ENK), RF-1086 og årsregnskap gratis fra samme system':
    'you want to file tax returns (AS and ENK), RF-1086, and annual accounts for free from one system',
  'du ønsker innsyn i kildekoden, selvdrift eller tilgang til hele API-et for egne agenter':
    'you want to inspect the source code, self-host, or access the full API for your own agents',
  'regnskapsbyrået ditt allerede jobber i PowerOffice Go og forventer samarbeid der':
    'your accounting bureau already works in PowerOffice Go and expects collaboration there',
  'du trenger AutoPay, bransjespesifikke partnerintegrasjoner eller en moden mobilapp i stor skala':
    'you need AutoPay, industry-specific partner integrations, or a mature mobile app at scale',
  'PowerOffice: priser': 'PowerOffice: pricing',
  'PowerOffice: årsoppgjør': 'PowerOffice: year-end',

  // Visma eAccounting
  'Visma eAccounting priser (2027): 159–279 kr/mnd mot 0 kr | Myntos':
    'Visma eAccounting pricing (2027): NOK 159–279/mo vs. NOK 0 | Myntos',
  'Start 159 kr/mnd (250 bilag/år) eller Smart 279 kr/mnd, med 12 mnd bindingstid og tillegg for bank og årsoppgjør.':
    'Start NOK 159/mo (250 vouchers/yr) or Smart NOK 279/mo, with 12-month lock-in and add-ons for bank and year-end.',
  'Visma eAccounting (del av Visma/Spiris) er et av de mest utbredte systemene i Norden, med oppstartspakke for faktura og pakker med 12 måneders bindingstid. Her er tallene side om side med Myntos.':
    'Visma eAccounting (part of Visma/Spiris) is one of the most widespread systems in the Nordics, offering a starter invoicing plan and 12-month binding accounting plans. Here are the numbers next to Myntos.',
  '0 kr, ingen bindingstid': 'NOK 0, no lock-in',
  'Start 159 kr/mnd, Smart 279 kr/mnd (12 mnd binding og forhåndsfakturering)':
    'Start NOK 159/mo, Smart NOK 279/mo (12-month lock-in and upfront billing)',
  'Ren fakturapakke': 'Invoice-only plan',
  'Fullt regnskap og faktura, 0 kr alltid': 'Full accounting and invoicing, NOK 0 forever',
  '0 kr første 12 mnd, deretter 119 kr/mnd (uten regnskap)':
    'NOK 0 first 12 months, then NOK 119/mo (no bookkeeping)',
  '250 bilag/år i Start; ubegrenset i Smart': '250 vouchers/yr on Start; unlimited on Smart',
  'Ekstra bruker 89 kr/mnd': 'Extra user NOK 89/mo',
  'Årsoppgjør (AS eller ENK)': 'Year-end (AS or ENK)',
  '109 kr/mnd som tilleggsmodul (1 308 kr/år)': 'NOK 109/mo add-on module (NOK 1,308/yr)',
  'Bank og integrasjoner': 'Bank and integrations',
  'camt.053/OCR/pain.001 og nettbutikk-/kassekoblinger (0 kr); direkte PSD2 fra 49 kr/mnd':
    'camt.053/OCR/pain.001 and webshop/POS connectors (NOK 0); live PSD2 from NOK 49/mo',
  '129 kr/mnd': 'NOK 129/mo',
  '4 kr per sendt/mottatt EHF': 'NOK 4 per sent/received EHF',
  'Tilbud, ordre og lager': 'Quotes, orders, and inventory',
  'Tilbud/ordre 119 kr/mnd; lager 149 kr/mnd': 'Quotes/orders NOK 119/mo; inventory NOK 149/mo',
  'Et aksjeselskap på Smart (279 kr/mnd) med bankintegrasjon (129 kr/mnd) og årsoppgjør (109 kr/mnd) betaler 6 204 kr i året eks. mva, før ekstra brukere (89 kr/mnd), lønnsslipper og 4 kr per EHF. På Start med 250 bilag og årsoppgjør blir summen 3 216 kr/år uten bankkobling.':
    'An AS on Smart (NOK 279/mo) with bank integration (NOK 129/mo) and year-end (NOK 109/mo) pays NOK 6,204 per year excl. VAT, before extra users (NOK 89/mo), payslips, and NOK 4 per EHF. On Start with 250 vouchers and year-end the total is NOK 3,216/yr without bank integration.',
  'I Myntos koster hele regnskapet med ubegrenset antall brukere og bilag, tilbud, lager, lønn, nettbutikk- og kassekoblinger og årsoppgjør 0 kr uten bindingstid (eller 588 kr/år eks. mva med KI Start for direkte PSD2-bankkobling).':
    'In Myntos, the full accounting suite with unlimited users and vouchers, quotes, inventory, payroll, webshop and POS connectors, and year-end costs NOK 0 with no lock-in (or NOK 588/yr excl. VAT with AI Start for live PSD2 bank integration).',
  'Direkte bankintegrasjon mot de fleste norske banker':
    'Direct bank integration with most Norwegian banks',
  'Egen mobilapp i appbutikkene og bred støtte i Visma/Spiris-økosystemet med mange ferdige partnerintegrasjoner':
    'Native mobile app in the app stores and broad support across the Visma/Spiris ecosystem with many turnkey partner integrations',
  'Etablert kundestøtte og bred kjennskap blant norske regnskapsførere':
    'Established customer support and widespread familiarity among Norwegian accountants',
  'Ingen 12 måneders bindingstid, ingen forhåndsfakturering og ingen ekstra kostnad per bruker':
    'No 12-month lock-in, no upfront annual billing, and no extra fee per user',
  'Tilbud, lager, lønn, prosjekter, EHF over Peppol og årsoppgjør er inkludert til 0 kr':
    'Quotes, inventory, payroll, projects, EHF over Peppol, and year-end included for NOK 0',
  'du vil unngå bindingstid, bilagsgrenser og mange månedlige tilleggsmoduler':
    'you want to avoid lock-in contracts, voucher caps, and stacked monthly add-ons',
  'du har flere brukere eller selskaper og vil ha alt samlet til 0 kr':
    'you have multiple users or companies and want everything together for NOK 0',
  'du vil ha offentlig kildekode, lagring i EØS og åpent API':
    'you want public source code, EEA hosting, and an open API',
  'du vil ha en ferdig kobling mot Visma-økosystemet eller utsendelse av B2C eFaktura':
    'you want ready-made integration with the Visma ecosystem or B2C eFaktura delivery',
  'du foretrekker en tradisjonell nordisk programvareleverandør med egen mobilapp':
    'you prefer a traditional Nordic software vendor with a native mobile app',
  'Visma eAccounting: årsoppgjør': 'Visma eAccounting: year-end',

  // Gratisregnskap.no
  'Myntos eller Gratisregnskap.no? Gratis regnskap | Myntos':
    'Myntos or Gratisregnskap.no? Free accounting | Myntos',
  'Permanent gratis grunnpakke med norsk datasenter og telefonsupport, men uten lønn og ENK-skattemelding.':
    'Permanently free base plan with Norwegian data centre and phone support, but without payroll and ENK tax return.',
  'Myntos og Gratisregnskap.no er to av svært få norske regnskapsprogrammer som er permanent gratis i grunnpakken. Her er en ærlig sammenligning av styrkene og manglene i begge.':
    'Myntos and Gratisregnskap.no are two of very few Norwegian accounting programs that are permanently free on their base plan. Here is an honest comparison of the strengths and gaps of both.',
  'Grunnpakke regnskap': 'Core accounting plan',
  '0 kr i grunnpakken': 'NOK 0 on the base plan',
  'EHF over Peppol': 'EHF over Peppol',
  '0 kr (sending og mottak)': 'NOK 0 (sending and receiving)',
  '0 kr (EDI over Peppol)': 'NOK 0 (EDI over Peppol)',
  'B2C eFaktura, AvtaleGiro, Digipost': 'B2C eFaktura, AvtaleGiro, Digipost',
  'B2C eFaktura og AvtaleGiro tidlig 2027; brevpost i 2027':
    'B2C eFaktura and AvtaleGiro early 2027; postal mail in 2027',
  '5 kr/stk (brevpost 12 kr/stk)': 'NOK 5/item (postal mail NOK 12/item)',
  'Mva-melding og AS-årsoppgjør': 'VAT return and AS year-end',
  '0 kr (mva, skattemelding, RF-1086, RR-0002)': 'NOK 0 (VAT, tax return, RF-1086, RR-0002)',
  '0 kr (mva, AS-skattemelding, RF-1086, RR-0002)':
    'NOK 0 (VAT, AS tax return, RF-1086, RR-0002)',
  '0 kr, innebygd': 'NOK 0, built in',
  'Ikke tilgjengelig foreløpig': 'Not available yet',
  'Lønn, a-melding og timelister': 'Payroll, A-melding, and timesheets',
  'camt.053, OCR og pain.001 (0 kr), pluss direkte PSD2 fra 49 kr/mnd':
    'camt.053, OCR, and pain.001 (NOK 0), plus live PSD2 from NOK 49/mo',
  'Filbasert bankavstemming (ikke Open Banking)': 'File-based bank reconciliation (no Open Banking)',
  'Kildekode og API': 'Source code and API',
  'Offentlig kildekode (selvdrift mulig) og åpent REST-API/MCP':
    'Public source code (self-hosting allowed) and open REST API / MCP',
  'Lukket kildekode': 'Closed source',
  'For et lite AS uten ansatte som bare sender faktura på e-post eller EHF, er Gratisregnskap.no 0 kr i året. Sender du B2C eFaktura, AvtaleGiro, Digipost eller brev, betaler du 5–12 kr per sending.':
    'For a small AS without employees only sending email or EHF invoices, Gratisregnskap.no is NOK 0 a year. Sending B2C eFaktura, AvtaleGiro, Digipost, or letters costs NOK 5–12 per item.',
  'Myntos er også 0 kr i året for både AS og ENK, og dekker i tillegg lønn med a-melding, timelister, prosjekter, reiseregninger, nettbutikk- og kassekoblinger og ENK-skattemelding uten tillegg. Valgfrie planer starter på 49 kr/mnd eks. mva for større KI-modeller og direkte PSD2-bankkobling.':
    'Myntos is also NOK 0 a year for both AS and ENK, and additionally covers payroll with A-melding, timesheets, projects, travel expenses, webshop and POS connectors, and ENK tax returns at no charge. Optional plans start at NOK 49/mo excl. VAT for larger AI models and live PSD2 bank integration.',
  'Kundestøtte på både telefon og e-post fra norsk leverandør':
    'Customer support by both phone and email from a Norwegian provider',
  'Støtte for utsendelse av B2C eFaktura og AvtaleGiro (begge planlagt tidlig i 2027 i Myntos), Digipost og fysisk brevpost (planlagt i løpet av 2027)':
    'Support for sending B2C eFaktura and AvtaleGiro (both planned for early 2027 in Myntos), Digipost, and physical postal mail (planned in 2027)',
  'Drift i norske datasentre (Myntos lagrer data i EU/EØS med KI i Norge og EU)':
    'Hosted in Norwegian data centres (Myntos stores data in EU/EEA with AI in Norway and the EU)',
  'Komplett lønnssystem med a-melding (A02/A03/A07), timelister, prosjekter, reiseregning og HR inkludert til 0 kr':
    'Complete payroll system with A-melding (A02/A03/A07), timesheets, projects, travel expenses, and HR included for NOK 0',
  'Skattemelding med næringsspesifikasjon for både ENK og AS, pluss direkte nettbutikk-, betalings- og kassekoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og webhook) til 0 kr':
    'Tax return with business specification for both ENK and AS, plus live webshop, payment, and POS connectors (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, and webhook) for NOK 0',
  'Offentlig kildekode (Elastic License 2.0) med mulighet for selvdrift, samt åpent REST-API og MCP for KI-agenter':
    'Public source code (Elastic License 2.0) with self-hosting, plus an open REST API and MCP for AI agents',
  'du driver ENK eller et AS som trenger lønn, a-melding, timelister, prosjekter eller reiseregninger til 0 kr':
    'you run an ENK or an AS needing payroll, A-melding, timesheets, projects, or travel expenses for NOK 0',
  'du vil kunne lese kildekoden, drifte systemet selv eller koble til egne verktøy via åpent API':
    'you want to read the source code, self-host, or connect your own tools via an open API',
  'du vil velge fritt mellom innebygd KI i Myntos eller helt manuell føring i søsterprogrammet Kronel':
    'you want to choose freely between built-in AI in Myntos or completely manual bookkeeping in sister program Kronel',
  'du driver et lite AS uten ansatte og ønsker telefonsupport fra leverandøren':
    'you run a small AS without employees and want phone support from the vendor',
  'du sender mange B2C eFakturaer, AvtaleGiro, Digipost eller fysiske brev til privatkunder':
    'you send many B2C eFaktura, AvtaleGiro, Digipost, or physical letters to private customers',

  // Regnio comparison (/sammenlign/regnio/)
  'Myntos eller Regnio? Gratis regnskap sammenlignet | Myntos':
    'Myntos or Regnio? Free accounting compared | Myntos',
  '0 kr i manuell kjerne for inntil 2 selskaper, med 2–10 kr per bruk for KI-bilag, e-postfaktura og SAF-T.':
    'NOK 0 manual core for up to 2 companies, with NOK 2–10 per use for AI receipts, email invoices, and SAF-T.',
  'Både Myntos og Regnio markedsfører seg som gratis norske regnskapsprogrammer for AS og ENK uten månedlig abonnement. Forskjellen ligger i hva som koster stykkpris per bruk, hvordan innleveringer og EHF håndteres, og om kildekoden er offentlig.':
    'Both Myntos and Regnio position themselves as free Norwegian accounting software for AS and ENK without a monthly subscription. The difference lies in what carries per-use fees, how statutory filings and EHF work, and whether the source code is public.',
  '0 kr/mnd for manuelt kjerneregnskap': 'NOK 0/mo for manual core accounting',
  'Antall selskaper inkludert': 'Companies included',
  '2 selskaper gratis, deretter 10 kr engangs per ekstra selskap':
    '2 companies free, then NOK 10 one-time per extra company',
  'KI-bilagstolkning': 'AI receipt reading',
  '0 kr ubegrenset («Lite» i Norge/EØS); valgfrie planer fra 49 kr/mnd':
    'NOK 0 unlimited ("Lite" in Norway/EEA); optional plans from NOK 49/mo',
  '2,50 kr per bilag (30 kr startkreditt inkludert)':
    'NOK 2.50 per receipt (NOK 30 starter credit included)',
  'camt.053/OCR/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd':
    'camt.053/OCR/pain.001 (NOK 0) or live PSD2 from NOK 49/mo',
  'Manuell gratis; KI-bankavstemming 5 kr per kjøring':
    'Manual free; AI bank reconciliation NOK 5 per run',
  'Faktura på e-post og EHF': 'Email invoices and EHF',
  '0 kr e-post og 0 kr Peppol EHF':
    'NOK 0 email and NOK 0 Peppol EHF',
  'PDF-nedlasting gratis; e-postutsendelse 2 kr per faktura':
    'PDF download free; email sending NOK 2 per invoice',
  'SAF-T-eksport (XML)': 'SAF-T export (XML)',
  '0 kr, ubegrenset': 'NOK 0, unlimited',
  '10 kr per SAF-T-fil': 'NOK 10 per SAF-T file',
  'Skatt, mva, RF-1086 og årsregnskap': 'Tax, VAT, RF-1086, and annual accounts',
  '0 kr direkte via Altinn (mva, AS/ENK skattemelding, RF-1086, RR-0002, a-melding)':
    'NOK 0 directly via Altinn (VAT, AS/ENK tax return, RF-1086, RR-0002, A-melding)',
  'Mva-beregning, Altinn-oppstilling, lønn og årsoppgjør i grunnpakken':
    'VAT calculation, Altinn summary, payroll, and year-end in the base plan',
  'Offentlig kildekode (ELv2, selvdrift mulig) og åpent REST-API (0 kr)':
    'Public source code (ELv2, self-hosting allowed) and open REST API (NOK 0)',
  'Lukket kildekode; aktivering av AI-agent 10 kr per selskap':
    'Closed source; AI agent activation NOK 10 per company',
  'For et selskap med 300 bilag, 12 bankavstemminger, 60 sendte e-postfakturaer og 1 SAF-T-eksport i året blir forbrukskostnaden i Regnio rundt 940 kr/år etter at startkreditten på 30 kr er brukt (eller 0 kr hvis alt føres 100 % manuelt uten KI, e-postutsendelse og SAF-T).':
    'For a company with 300 vouchers, 12 bank reconciliations, 60 emailed invoices, and 1 SAF-T export a year, usage fees in Regnio come to around NOK 940/year after the NOK 30 starter credit (or NOK 0 if everything is done 100% manually without AI, email sending, and SAF-T).',
  'I Myntos koster alle 300 bilag med KI «Lite», ubegrenset antall selskaper, filbasert bankavstemming, Peppol EHF, e-postutsendelse, nettbutikk- og kassekoblinger, SAF-T-eksport og alle Altinn-innleveringer 0 kr i året (eller 588 kr/år eks. mva med KI Start for direkte PSD2-bankkobling).':
    'In Myntos, all 300 vouchers with "Lite" AI, unlimited companies, file-based bank reconciliation, Peppol EHF, emailed invoices, webshop and POS connectors, SAF-T exports, and all Altinn filings cost NOK 0 per year (or NOK 588/yr excl. VAT with AI Start for live PSD2 bank integration).',
  'Egen bransjemodul for klinikker og helseaktører (Regnio Helse med timebestilling, Helfo-oppgjør, terminaloppgjør og behandlerlønn)':
    'Dedicated industry module for clinics and healthcare providers (Regnio Helse with online booking, Helfo reconciliation, terminal settlements, and practitioner payroll)',
  'Forbruksbasert betaling uten fast månedsplan hvis du bare trenger sporadiske KI-kjøringer på toppmodeller':
    'Pay-per-use billing with no monthly plan if you only need occasional AI runs on top models',
  'Innebygd KI «Lite» for bilagstolkning, e-postutsendelse, Peppol EHF, ubegrenset antall selskaper og SAF-T-eksport er 0 kr uten stykkpris':
    'Built-in "Lite" AI receipt reading, email invoicing, Peppol EHF, unlimited companies, and SAF-T exports are NOK 0 with no per-item fees',
  'Offentlig kildekode (Elastic License 2.0) som kan ettergås og driftes på egen server, samt fullt åpent REST-API og webhooks uten aktiveringsgebyr':
    'Public source code (Elastic License 2.0) that can be audited and self-hosted, plus a full open REST API and webhooks with no activation fee',
  'Direkte PSD2-bankkobling mot 90 norske banker med sanntidssaldo og BankID-betalinger på valgfrie planer fra 49 kr/mnd eks. mva':
    'Live PSD2 bank integration across 90 Norwegian banks with live balances and BankID payments on optional plans from NOK 49/mo excl. VAT',
  'du vil ha 0 kr på KI-bilagstolkning, Peppol EHF, SAF-T-eksport og ubegrenset antall selskaper uten mikrotransaksjoner':
    'you want NOK 0 for AI receipt reading, Peppol EHF, SAF-T export, and unlimited companies with no microtransactions',
  'du vil ha direkte Altinn-innlevering for AS eller ENK kombinert med offentlig kildekode og åpent API':
    'you want direct Altinn filing for AS or ENK combined with public source code and an open API',
  'du driver et regnskapsbyrå eller har flere selskaper og vil slippe stykkpriser per bilag og selskap':
    'you run an accounting firm or multiple companies and want to avoid per-voucher and per-company fees',
  'du driver en helseklinikk (fysioterapeut, kiropraktor, psykolog, tannlege eller fastlege) og trenger innebygd Helfo-oppgjør og pasientbooking':
    'you run a healthcare clinic (physiotherapist, chiropractor, psychologist, dentist, or GP) and need built-in Helfo settlement and patient booking',
  'du foretrekker en ren forhåndsbetalt saldo for sporadisk bruk i stedet for en fast månedlig KI-plan':
    'you prefer a prepaid balance for occasional usage instead of a fixed monthly AI plan',
  'Regnio: funksjoner og Regnio Helse': 'Regnio: features and Regnio Helse',

  // --- /sammenlign/ (index + Easypeasy + ReAI + Tripletex fix) ---
  'Leter du etter et alternativ til regnskapsprogrammet du har? Her er Myntos sammenlignet med Fiken, Tripletex, Conta, PowerOffice Go, Visma eAccounting, Gratisregnskap.no, Easypeasy, Regnio og ReAI, med prisene fra leverandørenes egne sider og en åpen oversikt over styrker og begrensninger. Se også vår samlede':
    'Looking for an alternative to your current accounting software? Here is Myntos compared with Fiken, Tripletex, Conta, PowerOffice Go, Visma eAccounting, Gratisregnskap.no, Easypeasy, Regnio, and ReAI, with prices from each provider’s own site and an open overview of strengths and limitations. Also see our complete',
  'oversikt over beste gratis regnskapsprogram (2027)':
    'overview of the best free accounting software (2027)',
  '0 kr i grunnpakke med bankhenting og EHF, men årsoppgjør (1 290–1 590 kr/år) og Autopilot (249–399 kr/mnd) koster ekstra.':
    'NOK 0 core with bank feed and EHF, while year-end filings (NOK 1,290–1,590/yr) and Autopilot (NOK 249–399/mo) cost extra.',
  'Årspris etter antall bilag fra 500 kr/år (15 bilag) til 4 500 kr/år (500 bilag), pluss gratis PDF-fakturagenerator uten bokføring.':
    'Annual pricing by voucher volume from NOK 500/yr (15 vouchers) to NOK 4,500/yr (500 vouchers), plus a free PDF invoice generator without bookkeeping.',
  'camt.053/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd (2,50 kr/betaling innenlands, 0 kr utland)':
    'camt.053/pain.001 (NOK 0) or live PSD2 from NOK 49/mo (NOK 2.50/domestic payment, NOK 0 foreign)',

  // /sammenlign/easypeasy/
  'Myntos eller Easypeasy? Gratis regnskap sammenlignet | Myntos':
    'Myntos or Easypeasy? Free accounting compared | Myntos',
  'Både Myntos og Easypeasy tilbyr et gratis regnskapsprogram uten månedspris for ENK og små AS. Den største forskjellen er hva som koster penger når du skal levere årsoppgjør, kjøre lønn eller bruke KI i hverdagen.':
    'Both Myntos and Easypeasy offer free accounting software with no monthly fee for ENK and small AS companies. The main difference is what costs money when filing year-end returns, running payroll, or using AI day to day.',
  '0 kr/mnd (uten bilags- eller omsetningsgrense)': 'NOK 0/mo (no voucher or turnover cap)',
  '0 kr (skattemelding, RF-1086 og RR-0002)': 'NOK 0 (tax return, RF-1086, and RR-0002)',
  'Skattemelding og årsoppgjør for ENK': 'Tax return and year-end for ENK',
  '0 kr (næringsspesifikasjon)': 'NOK 0 (business tax specification)',
  '0 kr (inkludert i gratisversjonen)': 'NOK 0 (included on the free tier)',
  'Ikke lansert ennå (oppført som kommer snart)': 'Not launched yet (listed as coming soon)',
  'KI-forslag til bokføring': 'AI bookkeeping suggestions',
  'Ubegrenset KI «Lite» (0 kr); valgfrie planer fra 49 kr/mnd':
    'Unlimited "Lite" AI (NOK 0); optional plans from NOK 49/mo',
  'Begrenset kvote gratis (ca. 25/år); Autopilot 249 kr/mnd (ENK) eller 399 kr/mnd (AS)':
    'Limited free quota (approx. 25/yr); Autopilot NOK 249/mo (ENK) or NOK 399/mo (AS)',
  Bankkobling: 'Bank integration',
  'Automatisk bankhenting inkludert i gratisversjonen': 'Automatic bank feed included on the free tier',
  'Kildekode og API / MCP': 'Source code and API / MCP',
  'Offentlig kildekode (selvdrift mulig), REST-API og MCP (0 kr)':
    'Public source code (self-hostable), REST API, and MCP (NOK 0)',
  'Lukket kildekode; gratis MCP-integrasjon mot Claude og ChatGPT':
    'Closed source; free MCP integration for Claude and ChatGPT',
  'Et ENK som leverer årsoppgjør fra Easypeasy betaler 1 290 kr/år (4 278 kr/år med Autopilot). Et AS betaler 1 590 kr/år for årsoppgjør (6 378 kr/år med Autopilot). Alle priser er eks. mva.':
    'An ENK filing year-end from Easypeasy pays NOK 1,290/yr (NOK 4,278/yr with Autopilot). An AS pays NOK 1,590/yr for year-end (NOK 6,378/yr with Autopilot). All prices excl. VAT.',
  'I Myntos koster kjerneregnskapet, ubegrenset KI «Lite», lønn med a-melding og hele årsoppgjøret for både ENK og AS 0 kr/år (eller 588 kr/år eks. mva med KI Start for direkte PSD2-bankkobling og sterkere KI-modeller).':
    'In Myntos, core accounting, unlimited "Lite" AI, payroll with A-melding, and full year-end filings for both ENK and AS cost NOK 0/yr (or NOK 588/yr excl. VAT on AI Start for live PSD2 bank sync and larger AI models).',
  'Automatisk henting av banktransaksjoner inkludert til 0 kr i grunnpakken (i Myntos krever direkte PSD2-bankkobling en betalt plan fra 49 kr/mnd eks. mva, mens camt.053-fil er 0 kr)':
    'Automatic bank transaction feed included at NOK 0 on the base tier (in Myntos, live PSD2 bank sync requires an optional paid plan from NOK 49/mo excl. VAT, while camt.053 files are NOK 0)',
  'Svært minimalistisk, oppgavebasert grensesnitt laget spesielt for helt ferske gründere':
    'Very minimalist, task-oriented interface tailored for first-time founders',
  'Årsoppgjør og skattemelding for både ENK og AS (inkludert RF-1086 og årsregnskap RR-0002) er 0 kr for alltid, mot 1 290–1 590 kr/år hos Easypeasy':
    'Year-end and tax returns for both ENK and AS (including RF-1086 and RR-0002) are NOK 0 forever, versus NOK 1,290–1,590/yr at Easypeasy',
  'Komplett lønn med a-melding, feriepenger, skattekort, timelister og HR er ferdig bygget og 0 kr i dag':
    'Complete payroll with A-melding, holiday pay, tax cards, timesheets, and HR is live today at NOK 0',
  'Ubegrenset innebygd KI «Lite» i Norge/EØS til 0 kr, og valgfrie KI-planer fra 49 kr/mnd eks. mva (mot 249–399 kr/mnd for Autopilot)':
    'Unlimited built-in "Lite" AI in Norway/EEA at NOK 0, with optional AI plans from NOK 49/mo excl. VAT (versus NOK 249–399/mo for Autopilot)',
  'Offentlig kildekode under Elastic License 2.0 med mulighet for egen drift og fullt REST-API':
    'Public source code under Elastic License 2.0 with self-hosting support and a full REST API',
  'du vil ha 0 kr også på skattemelding, RF-1086 og årsregnskap for ENK eller AS':
    'you want NOK 0 on tax returns, RF-1086, and annual accounts for ENK or AS as well',
  'du har ansatte eller tar ut lønn til deg selv i eget AS og trenger a-melding til 0 kr':
    'you have employees or pay yourself salary in your own AS and need A-melding at NOK 0',
  'du vil ha ubegrenset KI-bilagstolkning til 0 kr, offentlig kildekode og flere selskaper på samme konto':
    'you want unlimited AI receipt reading at NOK 0, public source code, and multiple companies under one account',
  'du vil ha automatisk bankhenting til 0 kr i hverdagen og ikke har noe imot å betale 1 290–1 590 kr/år for årsoppgjøret':
    'you want an automatic bank feed at NOK 0 day to day and do not mind paying NOK 1,290–1,590/yr for year-end',
  'du ikke trenger lønnsmodul ennå og foretrekker Easypeasys oppgavebaserte grensesnitt':
    'you do not need payroll yet and prefer Easypeasy’s task-based interface',

  // /sammenlign/reai/
  'Myntos eller ReAI? Pris og funksjoner sammenlignet | Myntos':
    'Myntos or ReAI? Pricing and features compared | Myntos',
  'ReAI dukker ofte opp når man søker etter gratis eller rimelig regnskapsprogram i Norge, blant annet med en gratis fakturagenerator på nett og bilagsbaserte årspakker fra 500 kr/år. Her er forskjellene mot Myntos (0 kr uansett antall bilag).':
    'ReAI often appears in searches for free or low-cost Norwegian accounting software, offering a free online invoice generator and voucher-tiered annual plans from NOK 500/yr. Here is how it compares with Myntos (NOK 0 regardless of voucher count).',
  '0 kr, for alltid (ubegrenset antall bilag)': 'NOK 0, forever (unlimited vouchers)',
  '500 kr/år (inntil 15 bilag), 1 500 kr/år (100 bilag), 3 000 kr/år (300 bilag), 4 500 kr/år (500 bilag)':
    'NOK 500/yr (up to 15 vouchers), NOK 1,500/yr (100), NOK 3,000/yr (300), NOK 4,500/yr (500)',
  'Gratis faktura': 'Free invoicing',
  'Full fakturering med bokføring, KID og 0 kr EHF': 'Full invoicing with bookkeeping, KID, and NOK 0 EHF',
  'Gratis PDF-fakturagenerator på nett (uten konto, uten bokføring og uten EHF)':
    'Free browser PDF invoice generator (no account, no bookkeeping, no EHF)',
  'Inkludert i betalt årspakke': 'Included in paid annual tier',
  'Mva, skattemelding og årsoppgjør': 'VAT, tax return, and year-end',
  '0 kr direkte via Altinn (AS og ENK)': 'NOK 0 directly via Altinn (AS and ENK)',
  'Automatisk bankintegrasjon inkludert i betalt årspakke':
    'Automatic bank integration included in paid annual tier',
  'Kildekode og selvdrift': 'Source code and self-hosting',
  'Offentlig kildekode (ELv2) og åpent REST-API (0 kr)':
    'Public source code (ELv2) and open REST API (NOK 0)',
  'Et lite holdingselskap (inntil 15 bilag) betaler 500 kr/år hos ReAI. Et vanlig lite ENK eller AS med 100–300 bilag i året betaler 1 500–3 000 kr/år, og 4 500 kr/år ved opptil 500 bilag (eks. mva).':
    'A small holding company (up to 15 vouchers) pays NOK 500/yr on ReAI. A typical small ENK or AS with 100–300 vouchers pays NOK 1,500–3,000/yr, and NOK 4,500/yr up to 500 vouchers (excl. VAT).',
  'I Myntos koster regnskapet 0 kr i året uansett om du har 15, 300 eller 5 000 bilag, inkludert EHF, lønn, mva og årsoppgjør (eller 588 kr/år eks. mva med KI Start for direkte PSD2-bankkobling).':
    'In Myntos, accounting costs NOK 0 per year whether you have 15, 300, or 5,000 vouchers, including EHF, payroll, VAT, and year-end filings (or NOK 588/yr excl. VAT on AI Start for live PSD2 bank sync).',
  'Forutsigbar alt-i-ett-pakke basert på bilagsvolum, med bankintegrasjon inkludert i årsprisen fra laveste nivå':
    'Predictable all-in-one annual tier by voucher volume, with bank integration included from the lowest tier',
  'Gratis enkel PDF-fakturagenerator direkte i nettleseren uten innlogging for engangsfakturaer':
    'Free one-off PDF invoice generator straight in the browser with no sign-up',
  'Permanent 0 kr uten bilagsgrense eller trinnvise hopp når bedriften vokser forbi 15, 100 eller 300 bilag':
    'Permanent NOK 0 with no voucher cap or tier jumps as the business passes 15, 100, or 300 vouchers',
  'Full dobbel bokføring, Peppol EHF og Altinn-innleveringer gratis uten prøveperiode':
    'Full double-entry bookkeeping, Peppol EHF, and Altinn filings free with no trial period',
  'Offentlig kildekode (Elastic License 2.0), åpent REST-API og valgfri selvdrift':
    'Public source code (Elastic License 2.0), open REST API, and optional self-hosting',
  'du vil ha et helt gratis regnskapsprogram som ikke blir dyrere når bilagstallet øker':
    'you want genuinely free accounting software that does not get more expensive as voucher volume grows',
  'du trenger ekte EHF-fakturering, lønn og årsoppgjør til 0 kr (ikke bare en frittstående PDF-generator)':
    'you need real EHF invoicing, payroll, and year-end filings at NOK 0 (not just a standalone PDF generator)',
  'du verdsetter offentlig kildekode, lagring i EØS og åpent API':
    'you value public source code, EEA data storage, and an open API',
  'du foretrekker en betalt årspris basert på faste bilagstrinn der direkte bankkobling følger med i samme pakke':
    'you prefer a paid annual voucher tier with direct bank integration bundled into one package',
  'du bare trenger å lage en enkelt PDF-faktura raskt i nettleseren uten konto eller bokføring':
    'you only need to generate a single quick PDF invoice in the browser without an account or bookkeeping',
};

const PATTERNS: readonly PatternRule[] = [
  { pattern: /^Myntos eller (.+)\?$/, replace: 'Myntos or $1?' },
  { pattern: /^Myntos mot (.+)$/, replace: 'Myntos vs. $1' },
  { pattern: /^Myntos og (.+) sammenlignet$/, replace: 'Myntos and $1 compared' },
  { pattern: /^Priser i Myntos og (.+)$/, replace: 'Prices in Myntos and $1' },
  { pattern: /^(.+), eks\. mva$/, replace: '$1, excl. VAT' },
  {
    pattern: /^Det (.+) har som Myntos ikke har i dag$/,
    replace: 'What $1 has that Myntos does not offer today',
  },
  { pattern: /^(.+) passer bedre hvis$/, replace: '$1 is a better fit if' },
  { pattern: /^Flytte fra (.+)$/, replace: 'Moving from $1' },
  { pattern: /^Se flytteguiden for (.+)$/, replace: 'See the migration guide for $1' },
  { pattern: /^Prøv Myntos ved siden av (.+)$/, replace: 'Try Myntos alongside $1' },
  {
    pattern:
      /^(.+) gir deg regnskapet som SAF-T-filer, en per år\. Last dem opp i Myntos, så kommer kontoene, kundene og leverandørene, inngående balanse og bilagene med, også for tidligere år\.$/,
    replace:
      '$1 gives you your books as SAF-T files, one per year. Upload them to Myntos to bring over accounts, customers, suppliers, opening balances, and vouchers, including earlier years.',
  },
  {
    pattern:
      /^Prisene er hentet fra (.+) sine egne sider 14\. desember 2026\. Priser endrer seg, så sjekk kildene før du bestemmer deg: de er alltid ferskere enn vi er\.$/,
    replace:
      'Prices were checked on $1’s own pages on 14 December 2026. Prices change, so check the sources before deciding: they are always more up to date than we are.',
  },
  {
    pattern:
      /^Gratis for alltid, uten betalingsopplysninger\. Last opp SAF-T-filene fra (.+), så ser du ditt eget regnskap i Myntos før du sier opp noe\.$/,
    replace:
      'Free forever, no payment details needed. Upload your SAF-T files from $1 to see your own books in Myntos before cancelling anything.',
  },
  ...GEO_DATE_PATTERNS,
  KR_AMOUNT_PATTERN,
];

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
