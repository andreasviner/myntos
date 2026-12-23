/**
 * English translations for `/llms/` (LLM documentation & AI support overview),
 * plus updated comparison and feature lines referencing LLM documentation.
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { PUBLIC_SHARED_EXACT } from "./public_shared";

const EXACT: Record<string, string> = {
  ...PUBLIC_SHARED_EXACT,
  // Page meta and hero
  'LLM-dokumentasjon og KI-støtte i Myntos': 'LLM documentation and AI support in Myntos',
  'Mange bruker ChatGPT, Claude, Gemini eller innebygd KI når de lurer på regnskap. Derfor publiserer Myntos en åpen, maskinlesbar dokumentasjon av hele programmet: hver side, hver knapp, hvert mva-unntak og hvert API-kall, holdt oppdatert automatisk av testene våre.':
    'Many people use ChatGPT, Claude, Gemini, or built-in AI when they have accounting questions. That is why Myntos publishes open, machine-readable documentation for the entire program: every page, every button label, every VAT edge case, and every API call, automatically kept up to date by our test suite.',
  'Åpne llms.txt': 'Open llms.txt',
  'Åpne llms-full.txt': 'Open llms-full.txt',
  'Hjelp og Kontohjelp': 'Help & Account Lookup',

  // Section 1: Three layers
  'Tre lag med veiledning og KI-støtte': 'Three layers of guidance and AI support',
  'Uansett om du ønsker rask hjelp rett inne i regnskapet eller foretrekker din egen KI-assistent, bygger svarene på de samme åpne reglene og dokumentene.':
    'Whether you want fast help directly inside your books or prefer your own AI assistant, the answers come from the same open rules and documentation.',
  Lag: 'Layer',
  'Hvem det passer for': 'Who it is for',
  'Hva du får': 'What you get',
  Pris: 'Price',
  'Innebygd i Myntos': 'Built into Myntos',
  'Deg som jobber i nettleseren': 'You working in the browser',
  'Kontekstuell sidehjelp (?) på hver side, Kontohjelp (NS 4102 og regnskapsordbok) og innebygd KI-chat i Norge og EU som leser regnskapet ditt uten modelltrening.':
    'Contextual page help (?) on every screen, Account Lookup (NS 4102 and accounting glossary), and built-in AI chat in Norway and the EU that reads your books without model training.',
  '0 kr («Lite» ubegrenset)': '0 NOK ("Lite" unlimited)',
  'Din egen KI som veileder': 'Your own AI as a guide',
  'ChatGPT, Claude, Gemini, Perplexity eller lokal modell':
    'ChatGPT, Claude, Gemini, Perplexity, or a local model',
  '0 kr, uten innlogging': '0 NOK, no sign-in',
  'Din egen KI-agent i regnskapet': 'Your own AI agent in the books',
  'Claude, ChatGPT, Cursor, Codex eller egne skript':
    'Claude, ChatGPT, Cursor, Codex, or your own scripts',
  '0 kr, per selskap': '0 NOK, per company',

  // Section 2: Freshness and try-it box
  'Hvorfor dokumentasjonen ikke blir utdatert': 'Why the documentation does not go stale',
  'En egen testpakke (': 'A dedicated test suite (',
  ') stopper enhver kodeendring dersom en ny side mangler hjelpeartikkel, en ny API-rute mangler en ferdighet, eller en lenke i':
    ') fails any code change if a new page lacks a help article, a new API route lacks a skill, or a link in',
  'peker på en fil som ikke finnes. Samtidig bygges':
    'points to a file that does not exist. At the same time,',
  'direkte fra de samme datatabellene som viser priser, selskapsformer og sammenligninger på nettsiden.':
    'is built directly from the same data tables that render pricing, company types, and comparisons on the website.',
  'Eksakte etiketter:': 'Exact UI labels:',
  'hjelpeartiklene gjengir de faktiske norske knappenavnene i «», slik at en KI slipper å gjette hvor du skal klikke.':
    'the help articles quote the exact Norwegian button labels in guillemets («»), so an AI never has to guess where you should click.',
  'Lovkrav rett i oppskriften:': 'Statutory rules right in the steps:',
  'bokføringsregler, irreversibel utstedelse av faktura, kreditnota og mva-unntak står beskrevet der valgene tas.':
    'bookkeeping rules, irreversible invoice issuance, credit notes, and VAT exceptions are documented right where the decision happens.',
  'Etterprøvbart i offentlig kildekode:': 'Verifiable in public source code:',
  'se hele kontrollen i': 'inspect the entire check in',
  'test_agent_surface.py på GitHub': 'test_agent_surface.py on GitHub',
  'Prøv det selv i din egen KI': 'Try it yourself in your own AI',
  'Lim inn en av linjene under i ChatGPT, Claude, Gemini eller en lokal modell som kan lese nettsider:':
    'Paste one of the lines below into ChatGPT, Claude, Gemini, or a local model that can read web pages:',
  'Spør om en konkret oppgave': 'Ask about a specific task',
  'Remote MCP Server (OAuth 2.1 + PKCE)': 'Remote MCP Server (OAuth 2.1 + PKCE)',
  Kopier: 'Copy',
  'Om innebygd KI i Myntos': 'About built-in AI in Myntos',
  'Selvhoste egen KI-modell': 'Self-host your own AI model',

  // Section 3: Endpoints and areas
  'Maskinlesbare innganger og fagområder': 'Machine-readable entry points and topic areas',
  'Alt er åpent tilgjengelig uten konto eller API-nøkkel. Hjelpebiblioteket dekker i dag':
    'Everything is openly available with no account or API key. Today the help library covers',
  'oppgaver fordelt på': 'tasks across',
  'fagområder, ved siden av': 'topic areas, alongside',
  'API-ferdigheter.': 'API skills.',
  Adresse: 'Address',
  Format: 'Format',
  'Hva den gir': 'What it provides',
  'Samlet produktoversikt generert direkte fra pris-, selskapsform- og sammenligningstabellene på nettsiden, slik at KI-søk får oppdaterte tall i ett kall.':
    'Consolidated product dossier generated directly from the website pricing, company-type, and comparison tables so AI search gets up-to-date facts in one request.',
  'Maskinlesbar metadata-indeks over alle hjelpeartiklene med tittel, beskrivelse, tema og hvilke sider hver artikkel hører til.':
    'Machine-readable metadata index of all help articles with title, description, topic area, and the pages each article covers.',
  'En kort steg-for-steg-artikkel per oppgave for en KI uten API-nøkkel som veileder deg i nettleseren.':
    'One short step-by-step article per task for an AI without an API key guiding you through the web app.',
  'En ferdighet per fagområde i Agent Skills-format med eksakte API-ruter, desimalstrenger og hva som må bekreftes før bokføring.':
    'One skill per domain in Agent Skills format with exact API routes, decimal-string amounts, and confirmation steps before posting.',
  'Full, live API-spesifikasjon for over 850 endepunkter med tilgangsnivå og godkjenningskrav per rute.':
    'Full live API specification covering over 850 endpoints with access scope and approval requirements per route.',
  'Remote MCP Server med OAuth 2.1 + PKCE og automatisk oppdagelse for ChatGPT, Claude, Gemini og Cursor.':
    'Remote MCP Server with OAuth 2.1 + PKCE and automatic discovery for ChatGPT, Claude, Gemini, and Cursor.',
  'Fagområder i hjelpebiblioteket': 'Topic areas in the help library',
  'Søk i alle artiklene i Kontohjelp →': 'Search all articles in Account Lookup →',

  // Help area labels rendered on /llms/
  'Kom i gang': 'Getting started',
  'Oversikt og frister': 'Overview & deadlines',
  'Bokfør og bilag': 'Bookkeeping & receipts',
  'Reise og kjørebok': 'Travel & mileage log',
  Bilag: 'Vouchers',
  'Regnskap og budsjett': 'Financials & budgets',
  'Analyse og KI-revisor': 'Analysis & AI Reviewer',
  'Faktura, tilbud og timer': 'Invoices, quotes & time',
  'Kunder og leverandører': 'Customers & suppliers',
  Bankavstemming: 'Bank reconciliation',
  'Merverdiavgift (MVA)': 'Value-added tax (VAT)',
  'Årsavslutning og periodisering': 'Year-end & accruals',
  Skattemelding: 'Tax return',
  'Aksjonærregister (RF-1086)': 'Shareholder register (RF-1086)',
  'Årsregnskap (RR-0002)': 'Annual accounts (RR-0002)',
  'Lønn og a-melding': 'Payroll & A-melding',
  Kontoplan: 'Chart of accounts',
  'Avdelinger og prosjekter': 'Departments & projects',
  Landbruk: 'Farming',
  'SAF-T og eksport': 'SAF-T & export',
  'Selskap og tilgang': 'Company & access',
  'KI og integrasjoner': 'AI & integrations',
  'Din konto': 'Your account',
  Tilbakemelding: 'Feedback',

  // Section 4: Honest limits
  'Hva dette ikke erstatter': 'What this does not replace',
  'God LLM-dokumentasjon gir presise svar døgnet rundt, men vi er åpne om grensene. Myntos har ikke en telefonbasert kundeserviceavdeling, og verken innebygd KI eller eksterne språkmodeller gir autorisert regnskaps- eller skatterådgivning.':
    'Strong LLM documentation provides precise answers around the clock, and we are open about its boundaries. Myntos does not operate a telephone call center, and neither built-in AI nor external language models provide authorized accounting or tax advice.',
  'Ved komplekse skattespørsmål bør du alltid dobbeltsjekke med Skatteetaten eller en statsautorisert regnskapsfører. Oppdager du en feil i programmet eller dokumentasjonen, kan du når som helst skrive til':
    'For complex tax questions, always verify with Skatteetaten or an authorized accountant. If you spot a bug in the app or documentation, you can write to',
  'eller bruke': 'at any time or use the',
  tilbakemeldingsskjemaet: 'feedback form',
  'uten å logge inn.': 'without signing in.',

  // Section 5: FAQ
  'Vanlige spørsmål': 'Frequently asked questions',
  'Koster det noe å bruke ChatGPT, Claude eller MCP sammen med Myntos?':
    'Does it cost anything to use ChatGPT, Claude, or MCP with Myntos?',
  'Nei. Både LLM-dokumentasjonen, hele REST-API-et og Remote MCP Server er inkludert til 0 kr for alle selskaper, uten søknadsprosess eller ekstra integrasjonspakke.':
    'No. The LLM documentation, the entire REST API, and the Remote MCP Server are included at 0 NOK for every company, with no application process or paid integration add-on.',
  'Kan en ekstern KI bokføre eller sende inn noe til Skatteetaten uten at jeg godkjenner?':
    'Can an external AI post entries or file with Skatteetaten without my approval?',
  'Du velger selv rettigheter per nøkkel (lese, skrive utkast eller bokføre) og kan kreve godkjenning for hver handling. Alt som sendes ut av Myntos til Skatteetaten eller Altinn venter alltid på deg under Godkjenning og sendes med din egen ID-porten. Ingen API-nøkkel kan flytte penger, endre kontonummer eller styre brukertilgang.':
    'You choose permissions per key (read, draft, or post) and can require approval for every action. Anything submitted out of Myntos to Skatteetaten or Altinn always waits for you under Approvals and is submitted with your own ID-porten login. No API key can move money, change a bank account number, or manage user access.',
  'Hvorfor er hjelpeartiklene under /llms/help/ skrevet på engelsk med norske knappenavn?':
    'Why are the help articles under /llms/help/ written in English with Norwegian button labels?',
  'Språkmodeller følger tekniske oppskrifter mest presist på engelsk, mens selve knappene, menyene og feilmeldingene på skjermen står på norsk bokmål i anførselstegn («»). Da kan både norske og engelsktalende brukere spørre sin egen KI på valgfritt språk og likevel få nøyaktig riktig knappenavn.':
    'Language models follow technical step-by-step instructions most accurately in English, while the on-screen buttons, menus, and error messages are quoted verbatim in Norwegian Bokmål inside guillemets («»). That lets both Norwegian and English users ask their AI in any language and still get the exact button names.',
  'Må jeg bruke KI for å få hjelp i Myntos?': 'Do I have to use AI to get help in Myntos?',
  'Nei. Du kan slå av all innebygd KI i selskapsinnstillingene og fortsatt bruke Kontohjelp, NS 4102-oppslaget, regnskapsordboken, hjelpeartiklene og vanlig e-postkontakt på kontakt@myntos.no. Vil du ha et helt manuelt regnskapsprogram uten KI, finnes også søsterprogrammet Kronel.':
    'No. You can switch off all built-in AI in company settings and still use Account Lookup, the NS 4102 chart lookup, the accounting glossary, the help articles, and email contact at kontakt@myntos.no. If you want a fully manual accounting program without AI, our sister product Kronel is also available.',

  // Updated comparison rows & funksjoner bullet
  'Innebygd sidehjelp, Kontohjelp og test-verifisert LLM-dokumentasjon (llms.txt, hjelpeartikler og MCP) som gjør at både innebygd KI og ChatGPT, Claude eller Gemini kan programmet i detalj':
    'Built-in page help, Account Lookup, and CI-verified LLM documentation (llms.txt, help articles, and MCP) so both built-in AI and ChatGPT, Claude, or Gemini know the program in detail',
  'Veiledning og støtte': 'Guidance and support',
  'E-post (kontakt@myntos.no), innebygd sidehjelp og KI-chat, pluss åpen LLM-dokumentasjon (llms.txt og MCP) for ChatGPT, Claude og Gemini (ikke telefonsupport)':
    'Email (kontakt@myntos.no), built-in page help and AI chat, plus open LLM documentation (llms.txt and MCP) for ChatGPT, Claude, and Gemini (no phone support)',
  'E-post (kontakt@myntos.no), innebygd sidehjelp og KI-chat, pluss åpen LLM-dokumentasjon (llms.txt og MCP) for ChatGPT, Claude og Gemini':
    'Email (kontakt@myntos.no), built-in page help and AI chat, plus open LLM documentation (llms.txt and MCP) for ChatGPT, Claude, and Gemini',
  'Egen kundestøtte på e-post og veiledning i programmet':
    'Dedicated email support and in-app guidance',
  'Kundeservice på chat, telefon og e-post, samt stort hjelpesenter':
    'Customer support via chat, phone, and email, plus an extensive help center',
  'Hjelpesenter og e-post; chat og telefon i Smart-pakken':
    'Help center and email; chat and phone in the Smart plan',
  'Remote MCP, engangs tilkoblingsnøkkel og test-verifisert LLM-dokumentasjon i llms.txt':
    'Remote MCP, one-time connection key, and CI-verified LLM documentation in llms.txt',
};

const PATTERNS: readonly PatternRule[] = [
  {
    pattern:
      /^Slik forstår ChatGPT, Claude, Gemini og innebygd KI hele Myntos: (\d+) test-verifiserte hjelpeartikler, (\d+) API-ferdigheter, llms\.txt og Remote MCP\.$/,
    replace:
      'How ChatGPT, Claude, Gemini, and built-in AI understand Myntos: $1 CI-verified help articles, $2 API skills, llms.txt, and Remote MCP.',
  },
  {
    pattern:
      /^(\d+) oppgaveartikler over (\d+) fagområder med eksakte norske knappenavn i «», rollekrav og feilmeldinger, samlet i \/llms\.txt og \/llms-full\.txt\.$/,
    replace:
      '$1 task help articles across $2 topic areas with exact Norwegian button labels in «», role requirements, and error messages, indexed in /llms.txt and /llms-full.txt.',
  },
  {
    pattern:
      /^(\d+) API-ferdigheter, OpenAPI 3\.1 og Remote MCP Server \(OAuth 2\.1 \+ PKCE\) med finkornet tilgang og menneskelig godkjenning før innsending\.$/,
    replace:
      '$1 API skills, OpenAPI 3.1, and a Remote MCP Server (OAuth 2.1 + PKCE) with fine-grained access and human approval before submission.',
  },
  {
    pattern:
      /^Vanlige hjelpesentre blir fort hengende etter når knapper flyttes eller nye regler kommer\. I Myntos ligger alle (\d+) hjelpeartiklene og (\d+) API-ferdighetene rett i kildekoden og leses inn ved hvert bygg\.$/,
    replace:
      'Traditional help centers quickly fall behind when buttons move or new rules arrive. In Myntos, all $1 help articles and $2 API skills live directly in the repository and are compiled into every build.',
  },
  {
    pattern:
      /^Hovedindeks for KI-assistenter og agenter: produktfakta, sikkerhetsregler og lenker til alle (\d+) ferdigheter og (\d+) hjelpeartikler\.$/,
    replace:
      'Main index for AI assistants and agents: product facts, safety rules, and links to all $1 skills and $2 help articles.',
  },
  {
    pattern: /^Vis listen over alle (\d+) API-ferdigheter$/,
    replace: 'Show the list of all $1 API skills',
  },
];

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;

