"""AI intent router for the signed-in front page («Hva kan jeg hjelpe med?»).

Turns a plain-language Norwegian (or English) request typed into the front-page
KI box into one of seven concrete, safe next steps inside Myntos:

- ``inline_answer``: answers a direct question (deadlines with live MVA payment
  status, unpaid invoices, VAT/bank balance, accounting rules) right on the
  front page together with verified Myntos page links (e.g. ``/frister/``).
- ``ki_chat``: opens ``/ki/`` and immediately asks Myntos KI (chosen for
  graphs/charts, deep analysis, and comparisons).
- ``faktura_fyll``: opens ``/faktura/``, expands the invoice composer, pastes
  the text into the invoice AI box, and runs the native invoice auto-fill.
- ``tilbud_fyll``: opens ``/tilbud/`` with a prefilled quote or order
  confirmation draft (grounded via :mod:`myntos.domain.faktura.drafting`).
- ``kontantstrom_fyll``: opens ``/kontantstrom/`` with direction, description,
  amount, date, counterparty, category and VAT code prefilled for review.
- ``manuelt_bilag_fyll``: opens ``/manuelt-bilag/`` with date, description,
  explanation and balanced debit/credit rows validated against the company's
  active chart of accounts.
- ``navigate``: opens a specific Myntos page from the curated allowlist
  (:data:`APP_ROUTES`).

**Nothing is ever created, posted, issued or sent automatically.** The router
is strictly read-only/preview (``KEY_PREVIEW``). Every URL comes from
:data:`APP_ROUTES` so the model can never invent a dead link or an external
redirect, every monetary figure is a :class:`~decimal.Decimal`, and when no
model is configured or an answer does not parse, deterministic deadline answers
and Norwegian intent matching keep responding cleanly instead of leaving the
user stuck.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.i18n import Language
from myntos.domain.bilag.interpretation import parse_amount
from myntos.domain.faktura import drafting
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.ki import chat_charts, chat_context
from myntos.domain.ledger import landbruk, vatstatus
from myntos.domain.ledger.cashflow import CashFlowDirection, CashFlowType, types_for
from myntos.domain.ledger.chart import LANDBRUK_ACCOUNTS, TAX_CODES_BY_CODE
from myntos.domain.ledger.models import Account, Company, Party, PartyType
from myntos.domain.ledger.parties import list_parties
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.integrations import brreg, loynd

logger = logging.getLogger(__name__)

MAX_ROUTER_TEXT_CHARS = 2000
_ROUTER_MAX_TOKENS = 480
_INLINE_ANSWER_MAX_TOKENS = 500

RouteActionKind = Literal[
    "inline_answer",
    "ki_chat",
    "faktura_fyll",
    "tilbud_fyll",
    "kontantstrom_fyll",
    "manuelt_bilag_fyll",
    "navigate",
]

QuotePrefillKind = Literal["tilbud", "ordrebekreftelse"]


@dataclass(frozen=True)
class AppRoute:
    """One verified internal destination inside Myntos."""

    id: str
    href: str
    label: str
    description: str
    keywords: tuple[str, ...]


# Curated allowlist of signed-in working routes. Every href is asserted against
# ``frontend/src/pages/`` in ``tests/test_ki_router.py`` so a renamed or removed
# page never becomes a silent 404 from the front-page assistant.
APP_ROUTES: tuple[AppRoute, ...] = (
    AppRoute(
        id="ki",
        href="/ki/",
        label="KI-chat",
        description="Spør Myntos KI om tall, grafer, bilag, fakturaer og frister.",
        keywords=("ki", "ai", "chat", "assistent", "spør"),
    ),
    AppRoute(
        id="faktura",
        href="/faktura/",
        label="Faktura",
        description="Se fakturaer, kreditnotaer, gjentakende fakturaer og betalingsstatus.",
        keywords=("faktura", "fakturaer", "kreditnota", "salgsdokument", "purring", "ehf"),
    ),
    AppRoute(
        id="faktura_ny",
        href="/faktura/?ny=1",
        label="Ny faktura",
        description="Opprett en ny salgsfaktura (EHF eller PDF).",
        keywords=("ny faktura", "lag faktura", "opprett faktura", "send faktura"),
    ),
    AppRoute(
        id="tilbud",
        href="/tilbud/",
        label="Tilbud og ordre",
        description="Lag og følg opp pristilbud og ordrebekreftelser.",
        keywords=("tilbud", "pristilbud", "ordrebekreftelse", "ordre"),
    ),
    AppRoute(
        id="kontantstrom",
        href="/kontantstrom/",
        label="Betaling og bilag",
        description="Registrer betalinger, last opp kvitteringer og se kontantstrømmen.",
        keywords=("kontantstrøm", "betaling", "betalinger", "kvittering", "utgift", "kjøp"),
    ),
    AppRoute(
        id="kontantstrom_ut",
        href="/kontantstrom/?retning=ut",
        label="Registrer betaling",
        description="Før en utbetaling, kjøp eller kvittering (penger ut).",
        keywords=("registrer betaling", "før utgift", "penger ut", "utbetaling"),
    ),
    AppRoute(
        id="kontantstrom_inn",
        href="/kontantstrom/?retning=inn",
        label="Registrer inntekt",
        description="Før en innbetaling, kontantsalg eller Vipps-salg (penger inn).",
        keywords=("registrer inntekt", "før inntekt", "penger inn", "innbetaling"),
    ),
    AppRoute(
        id="innkommende",
        href="/innkommende/",
        label="Mottatt",
        description="Innboks for mottatte EHF-fakturaer og e-postbilag.",
        keywords=("mottatt", "innkommende", "innboks", "ehf mottatt", "e-postbilag"),
    ),
    AppRoute(
        id="leverandorfaktura",
        href="/leverandorfaktura/",
        label="Leverandørfakturaer",
        description="Ubetalte leverandørfakturaer, forfall, leverandørgjeld (2400) og valuta.",
        keywords=(
            "leverandørfaktura",
            "leverandørfakturaer",
            "regninger",
            "ubetalte regninger",
            "2400",
            "gjeld",
        ),
    ),
    AppRoute(
        id="analyse",
        href="/analyse/",
        label="Analyse og KI-revisor",
        description="Resultatoversikt over tid, Dyp KI-analyse og KI-revisor.",
        keywords=("ki-revisor", "revisor", "dyp ki-analyse", "analysesiden", "analyse-siden"),
    ),
    AppRoute(
        id="bank",
        href="/bank/",
        label="Bankavstemming",
        description="Les inn kontoutskrift fra banken og avstem mot bilag.",
        keywords=("bank", "bankavstemming", "kontoutskrift", "camt", "avstemme bank"),
    ),
    AppRoute(
        id="betalinger",
        href="/betalinger/",
        label="Betalinger og remittering",
        description="Utbetalingsfiler (pain.001), OCR/KID (camt.054) og bankkobling.",
        keywords=(
            "remittering",
            "pain.001",
            "ocr",
            "kid",
            "camt.054",
            "betale regninger",
            "utbetalinger",
        ),
    ),
    AppRoute(
        id="firmakort",
        href="/firmakort/",
        label="Firmakort",
        description="Import av kredittkorttransaksjoner (2490) og månedlig kortoppgjør.",
        keywords=("firmakort", "kredittkort", "eurocard", "pleo", "2490"),
    ),
    AppRoute(
        id="bilag",
        href="/bilag/",
        label="Bilag",
        description="Alle bokførte bilag i selskapet på tvers av alle journaler.",
        keywords=("bilag", "bilagsarkiv", "hovedbok", "posteringer", "alle bilag"),
    ),
    AppRoute(
        id="manuelt_bilag",
        href="/manuelt-bilag/",
        label="Manuelt bilag",
        description="Før frie debet- og kreditposteringer, omposteringer og årsoppgjørsbilag.",
        keywords=("manuelt bilag", "ompostering", "debet", "kredit", "fri postering"),
    ),
    AppRoute(
        id="regnskap",
        href="/regnskap/",
        label="Regnskapet år for år",
        description="Resultatregnskap, balanse, saldobalanse og hovedbok for hvert år.",
        keywords=(
            "resultatregnskap",
            "balanse",
            "saldobalanse",
            "regnskapet år for år",
            "rapporter",
        ),
    ),
    AppRoute(
        id="mva",
        href="/mva/",
        label="Mva-melding",
        description="Beregn, kontroller og lever mva-meldingen til Skatteetaten.",
        keywords=("mva", "mva-melding", "merverdiavgift", "moms", "termin", "momsmelding"),
    ),
    AppRoute(
        id="mva_justeringer",
        href="/mva-justeringer/",
        label="Uttak og justering (mva)",
        description="Mva-justering på kapitalvarer, uttak, tilbakeføring og tap på krav.",
        keywords=("mva-justering", "justeringsregel", "kapitalvare", "uttak mva"),
    ),
    AppRoute(
        id="toll_og_mva",
        href="/toll-og-mva/",
        label="Toll, spesial-mva og fiskeri",
        description=(
            "Tolldeklarasjon (kode 81-85), forholdsmessig mva, OSS/VOEC og mva-kompensasjon."
        ),
        keywords=("toll", "tolldeklarasjon", "import", "innførsel", "voec", "oss", "fiskeri"),
    ),
    AppRoute(
        id="frister",
        href="/frister/",
        label="Frister",
        description="Kommende lovpålagte frister hos Skatteetaten og Brønnøysund.",
        keywords=("frister", "frist", "forfallsdatoer", "kalender", "innleveringsfrist"),
    ),
    AppRoute(
        id="meldinger",
        href="/meldinger/",
        label="Meldinger og krav",
        description="Altinn-meldinger, kvitteringer, skatteoppgjør og åpne skattekrav.",
        keywords=(
            "altinn",
            "meldinger",
            "dialogporten",
            "skattekrav",
            "krav og betalinger",
            "skatteoppgjør",
        ),
    ),
    AppRoute(
        id="skattemelding",
        href="/skattemelding/",
        label="Skattemelding",
        description="Næringsspesifikasjon og skattemelding for AS og ENK til Altinn.",
        keywords=(
            "skattemelding",
            "næringsspesifikasjon",
            "selvangivelse",
            "skatt",
            "forskuddsskatt",
        ),
    ),
    AppRoute(
        id="aksjonaer",
        href="/aksjonaer/",
        label="Aksjonærregisteroppgave",
        description="Aksjeeierbok og innlevering av RF-1086 til Skatteetaten.",
        keywords=("aksjonær", "aksjonærregisteroppgave", "rf-1086", "aksjeeierbok", "aksjer"),
    ),
    AppRoute(
        id="aarsregnskap",
        href="/aarsregnskap/",
        label="Årsregnskap",
        description="Årsregnskap med noter og innsending (RR-0002) til Regnskapsregisteret.",
        keywords=("årsregnskap", "rr-0002", "regnskapsregisteret", "noter"),
    ),
    AppRoute(
        id="arsavslutning",
        href="/arsavslutning/",
        label="Årsavslutning",
        description="Avslutt eller gjenåpne regnskapsåret og disponere årsresultatet.",
        keywords=("årsavslutning", "avslutt år", "årsoppgjør", "disponering", "lukk år"),
    ),
    AppRoute(
        id="inngaende_balanse",
        href="/inngaende-balanse/",
        label="Inngående balanse",
        description="Legg inn inngående balanse ved oppstart i Myntos.",
        keywords=("inngående balanse", "ib", "åpningsbalanse"),
    ),
    AppRoute(
        id="saft",
        href="/saft/",
        label="SAF-T",
        description="Eksporter regnskapet som SAF-T XML/ZIP eller Excel-sikkerhetskopi.",
        keywords=("saf-t", "saft", "eksport", "bokettersyn", "backup", "sikkerhetskopi"),
    ),
    AppRoute(
        id="tidligere_program",
        href="/tidligere-program/",
        label="Hent fra annet program",
        description=(
            "Importer regnskap fra Fiken, Tripletex, PowerOffice Go, Conta eller CSV/SAF-T."
        ),
        keywords=("importer", "import", "flytt regnskap", "tidligere program", "bytt program"),
    ),
    AppRoute(
        id="tidligere_fiken",
        href="/tidligere-program/?fra=fiken",
        label="Hent fra Fiken",
        description="Importer regnskapet ditt fra Fiken via SAF-T.",
        keywords=("fiken", "fra fiken", "flytt fra fiken"),
    ),
    AppRoute(
        id="tidligere_tripletex",
        href="/tidligere-program/?fra=tripletex",
        label="Hent fra Tripletex",
        description="Importer regnskap og bilagsutskrifter fra Tripletex.",
        keywords=("tripletex", "fra tripletex", "flytt fra tripletex"),
    ),
    AppRoute(
        id="tidligere_poweroffice",
        href="/tidligere-program/?fra=poweroffice-go",
        label="Hent fra PowerOffice Go",
        description="Importer regnskapet ditt fra PowerOffice Go via SAF-T.",
        keywords=("poweroffice", "poweroffice go", "fra poweroffice"),
    ),
    AppRoute(
        id="tidligere_conta",
        href="/tidligere-program/?fra=conta",
        label="Hent fra Conta",
        description="Importer regnskapet ditt fra Conta via SAF-T.",
        keywords=("conta", "fra conta", "flytt fra conta"),
    ),
    AppRoute(
        id="lonn",
        href="/lonn/",
        label="Lønn",
        description="Ansatte, skattekort, lønnskjøring, feriepenger, OTP og lønnsslipper.",
        keywords=(
            "lønn",
            "lønnskjøring",
            "lønnsslipp",
            "skattekort",
            "feriepenger",
            "otp",
            "ansatt",
        ),
    ),
    AppRoute(
        id="amelding",
        href="/amelding/",
        label="A-melding",
        description="Forhåndsvis og send månedlig a-melding (A02/A03/A07) til Skatteetaten.",
        keywords=("a-melding", "amelding", "a02", "a07", "arbeidsgiveravgift", "aga"),
    ),
    AppRoute(
        id="fravaer",
        href="/fravaer/",
        label="Ferie og fravær",
        description="Feriesaldo, ferieønsker, sykemelding, NAV-refusjon og inntektsmelding.",
        keywords=("ferie", "fravær", "sykemelding", "egenmelding", "nav", "inntektsmelding"),
    ),
    AppRoute(
        id="hr",
        href="/hr/",
        label="HR og personal",
        description="Personalmappe, arbeidsavtaler, onboarding, sertifikater og utstyr.",
        keywords=("hr", "personal", "arbeidsavtale", "onboarding", "personalmappe"),
    ),
    AppRoute(
        id="vaktplan",
        href="/vaktplan/",
        label="Vaktplan og kapasitet",
        description="Ukentlige vaktplaner, skift, vaktbytter og ressursplanlegging.",
        keywords=("vaktplan", "vakt", "skift", "turnus", "kapasitet"),
    ),
    AppRoute(
        id="timer",
        href="/timer/",
        label="Timer og prosjekter",
        description="Timeregistrering, prosjekter, fakturerbare timer og prosjektregnskap.",
        keywords=("timer", "timeliste", "timeregistrering", "prosjekt", "prosjekter", "stempling"),
    ),
    AppRoute(
        id="reise",
        href="/reise/",
        label="Reise og kjørebok",
        description="Reiseregning, diett, utlegg og kjørebok med statens satser.",
        keywords=("reise", "reiseregning", "kjørebok", "utlegg", "diett", "kilometer", "km"),
    ),
    AppRoute(
        id="parter",
        href="/parter/",
        label="Kunder og leverandører",
        description="Oversikt over kunder, leverandører, reskontro og registerkontroll.",
        keywords=(
            "kunder",
            "kunde",
            "leverandører",
            "leverandør",
            "parter",
            "motparter",
            "kontakter",
        ),
    ),
    AppRoute(
        id="produkter",
        href="/produkter/",
        label="Produktregister",
        description="Varer, tjenester, priser, enheter og salgskontoer.",
        keywords=("produkter", "produkt", "varer", "tjenester", "prisliste", "produktregister"),
    ),
    AppRoute(
        id="lager",
        href="/lager/",
        label="Lager og innkjøp",
        description="Varelager, FIFO/snittkost, varetelling, plukkliste og innkjøpsordrer.",
        keywords=("lager", "varelager", "varetelling", "innkjøpsordre", "plukkliste"),
    ),
    AppRoute(
        id="crm",
        href="/crm/",
        label="CRM og salgspipeline",
        description="Salgsmuligheter, kontaktpersoner og oppfølgingsaktiviteter.",
        keywords=("crm", "pipeline", "salgsmuligheter", "salgspipeline"),
    ),
    AppRoute(
        id="oppgjor",
        href="/oppgjor/",
        label="Oppgjør og Z-rapport",
        description="Import av Vipps-, Stripe- og Klarna-oppgjør samt dagsoppgjør (Z-rapport).",
        keywords=("oppgjør", "vipps", "stripe", "klarna", "z-rapport", "dagsoppgjør", "kasse"),
    ),
    AppRoute(
        id="attestering",
        href="/attestering/",
        label="Attestering",
        description="Godkjenning av leverandørfakturaer og reiseregninger.",
        keywords=("attestering", "attestere", "godkjenne faktura", "godkjenningsflyt"),
    ),
    AppRoute(
        id="autopost",
        href="/autopost/",
        label="Automatisk bokføring",
        description="Regler for automatisk kontering av innkommende EHF-fakturaer.",
        keywords=("autopost", "automatisk bokføring", "konteringsregler", "leverandørregler"),
    ),
    AppRoute(
        id="massefakturering",
        href="/massefakturering/",
        label="Utsendelse og purreplan",
        description="Kundegrupper, massefakturering, automatisk purring og inkassoeksport.",
        keywords=("massefakturering", "purreplan", "inkasso", "kundegrupper", "pakkseddel"),
    ),
    AppRoute(
        id="budsjett",
        href="/budsjett/",
        label="Budsjett",
        description="Resultat-, balanse- og likviditetsbudsjett med avvik og scenarioer.",
        keywords=("budsjett", "budsjettere", "scenario", "avvik mot budsjett"),
    ),
    AppRoute(
        id="likviditet",
        href="/likviditet/",
        label="Likviditetsprognose",
        description="90-dagers likviditetsprognose fra banksaldo, åpne fakturaer, mva og lønn.",
        keywords=("likviditet", "likviditetsprognose", "prognose", "kontantbeholdning"),
    ),
    AppRoute(
        id="laan",
        href="/laan/",
        label="Lån og utbytte",
        description="Låneavtaler, nedbetalingsplaner, renter og aksjeutbytte for AS.",
        keywords=("lån", "utbytte", "nedbetalingsplan", "renter", "aksjeutbytte"),
    ),
    AppRoute(
        id="verdipapirer",
        href="/verdipapirer/",
        label="Verdipapirer og formue",
        description="Eide aksjer, fond, fritaksmetoden og formuesverdier.",
        keywords=("verdipapirer", "fond", "eide aksjer", "fritaksmetoden", "formue"),
    ),
    AppRoute(
        id="anlegg",
        href="/anlegg/",
        label="Anlegg og avskrivning",
        description="Anleggsregister for driftsmidler og saldoavskrivning.",
        keywords=("anlegg", "anleggsregister", "driftsmidler", "avskrivning", "saldoavskrivning"),
    ),
    AppRoute(
        id="periodisering",
        href="/periodisering/",
        label="Periodisering",
        description="Fordel forskuddsbetalte kostnader og inntekter over flere måneder.",
        keywords=("periodisering", "periodisere", "forskuddsbetalt", "avsetning"),
    ),
    AppRoute(
        id="avstemming",
        href="/avstemming/",
        label="Avstemming",
        description="Avstemmingssenter for bank, reskontro, mva, lønn og skatt.",
        keywords=("avstemming", "balanseavstemming", "reskontroavstemming", "revisordokumentasjon"),
    ),
    AppRoute(
        id="kontoplan",
        href="/kontoplan/",
        label="Kontoplan",
        description="Se og rediger selskapets kontoplan (NS 4102) og bankkontoer.",
        keywords=("kontoplan", "kontoer", "ns 4102", "opprett konto", "merk som bankkonto"),
    ),
    AppRoute(
        id="avdelinger",
        href="/avdelinger/",
        label="Avdelinger",
        description="Avdelinger, prosjekter og driftsgrener (dimensjoner).",
        keywords=("avdelinger", "avdeling", "dimensjoner", "driftsgren"),
    ),
    AppRoute(
        id="perioder",
        href="/perioder/",
        label="Periodelås og hendelseslogg",
        description="Lås regnskapsmåneder og se hendelsesloggen.",
        keywords=("periodelås", "lås periode", "hendelseslogg", "revisjonsspor"),
    ),
    AppRoute(
        id="avtaler",
        href="/avtaler/",
        label="Avtaler, utleie og HMS",
        description="Kontrakter, husleieavtaler med KPI-regulering og HMS-sjekklister.",
        keywords=("avtaler", "kontrakt", "leieavtale", "husleie", "hms"),
    ),
    AppRoute(
        id="forening",
        href="/forening/",
        label="Forening og stiftelse",
        description="Medlemsregister, kontingent, § 6-50-gaver og momskompensasjon.",
        keywords=("forening", "stiftelse", "kontingent", "gaver", "momskompensasjon"),
    ),
    AppRoute(
        id="klimaregnskap",
        href="/klimaregnskap/",
        label="Klimaregnskap (ESG)",
        description="CO2e-utslipp (Scope 1/2/3) beregnet fra bokførte kostnader.",
        keywords=("klimaregnskap", "klima", "esg", "co2", "utslipp", "bærekraft"),
    ),
    AppRoute(
        id="konsern",
        href="/konsern/",
        label="Konsern og avansert skatt",
        description="Konsernkonsolidering, elimineringer, mellombalanse og konsernbidrag.",
        keywords=("konsern", "konsolidering", "konsernbidrag", "mellombalanse", "rf-1321"),
    ),
    AppRoute(
        id="byraa",
        href="/byraa/",
        label="Byråkontroll og AML",
        description="Kundekontroll (AML/KYC), oppdragsavtaler (GRFS) og byråsjekklister.",
        keywords=("byrå", "aml", "kyc", "hvitvasking", "oppdragsavtale", "grfs"),
    ),
    AppRoute(
        id="avvikling",
        href="/avvikling/",
        label="Avvikling og SAF-T-årsoppgjør",
        description="Avvikling/oppløsning av AS og selvstendig SAF-T-årsoppgjør.",
        keywords=("avvikling", "oppløsning", "legge ned as", "slette as"),
    ),
    AppRoute(
        id="selskap",
        href="/organisasjon/#selskap",
        label="Innstillinger for selskapet",
        description="Bankkontoer, mva-registrering, adresse, bekreftelse i Altinn og selskapsinfo.",
        keywords=(
            "selskapsinnstillinger",
            "bankkonto",
            "kontonummer",
            "endre adresse",
            "bekreft selskap",
            "innstillinger",
        ),
    ),
    AppRoute(
        id="medlemmer",
        href="/organisasjon/#medlemmer",
        label="Medlemmer og tilgang",
        description="Inviter kollegaer eller regnskapsfører og administrer roller.",
        keywords=("inviter", "medlemmer", "brukere", "tilgang", "roller", "regnskapsfører"),
    ),
    AppRoute(
        id="ki_innstillinger",
        href="/organisasjon/#ki",
        label="KI-innstillinger",
        description="Slå KI av eller på for selskapet.",
        keywords=("slå av ki", "slå på ki", "ki-innstillinger"),
    ),
    AppRoute(
        id="planer",
        href="/planer/",
        label="KI-planer",
        description="Se ukekvote, velg eller bytt KI-plan (Start, Pluss, Pro, Ekspert).",
        keywords=("ki-plan", "ki-planer", "abonnement", "kvote", "oppgrader", "ultra"),
    ),
    AppRoute(
        id="nytt_selskap",
        href="/nytt-selskap/",
        label="Legg til selskap",
        description="Sett opp et nytt regnskap fra organisasjonsnummer eller Altinn.",
        keywords=("nytt selskap", "legg til selskap", "opprett selskap"),
    ),
    AppRoute(
        id="klienter",
        href="/klienter/",
        label="Klientoversikt",
        description="Oversikt over alle selskaper og frister for regnskapsførere.",
        keywords=("klienter", "klientoversikt", "alle selskaper"),
    ),
    AppRoute(
        id="utvikler",
        href="/utvikler/",
        label="Utviklerinnstillinger",
        description="API-nøkler, KI-agenter, MCP, OAuth, sandkasse og egen KI-backend.",
        keywords=("utvikler", "api-nøkkel", "api", "mcp", "oauth", "sandkasse", "egen ki"),
    ),
    AppRoute(
        id="godkjenning",
        href="/godkjenning/",
        label="Godkjenning",
        description="Godkjenn eller avslå ventende forespørsler fra KI-agenter.",
        keywords=("godkjenning", "agentforespørsel", "ventende godkjenning"),
    ),
    AppRoute(
        id="webhooks",
        href="/webhooks/",
        label="Utgående webhooks",
        description="Konfigurer webhooks for hendelser i regnskapet.",
        keywords=("webhook", "webhooks"),
    ),
    AppRoute(
        id="kontohjelp",
        href="/kontohjelp/",
        label="Kontohjelp og ordbok",
        description="Slå opp NS 4102-kontoer, mva-regler og regnskapsordboken.",
        keywords=("kontohjelp", "regnskapsordbok", "ordbok", "hjelpeartikler"),
    ),
    AppRoute(
        id="konto",
        href="/konto/",
        label="Din konto",
        description="Passord, tofaktorautentisering (2FA), passnøkler, BankID og økter.",
        keywords=("din konto", "passord", "2fa", "tofaktor", "passnøkkel", "bankid", "logg ut"),
    ),
    AppRoute(
        id="tilbakemelding",
        href="/tilbakemelding/",
        label="Tilbakemelding",
        description="Send anonym feilmelding eller forslag til Myntos.",
        keywords=("tilbakemelding", "feilmelding", "bug", "rapporter feil"),
    ),
)

APP_ROUTES_BY_ID: dict[str, AppRoute] = {route.id: route for route in APP_ROUTES}
APP_ROUTES_BY_HREF: dict[str, AppRoute] = {route.href: route for route in APP_ROUTES}


# --- Structured prefill payloads (Decimal end-to-end) -------------------------------


class TilbudPrefillLine(BaseModel):
    description: str
    quantity: Decimal
    unit_code: str = "EA"
    unit_price: Decimal
    tax_code: str = "3"


class TilbudPrefill(BaseModel):
    quote_kind: QuotePrefillKind = "tilbud"
    party_id: int | None = None
    buyer_name: str | None = None
    buyer_orgnr: str | None = None
    buyer_address_line: str | None = None
    buyer_postal_code: str | None = None
    buyer_city: str | None = None
    buyer_is_business: bool | None = None
    buyer_reference: str | None = None
    delivery_date: date | None = None
    valid_until: date | None = None
    lines: list[TilbudPrefillLine] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class KontantstromPrefill(BaseModel):
    direction: Literal["inn", "ut"] | None = None
    description: str | None = None
    gross_amount: Decimal | None = None
    occurred_on: date | None = None
    party_id: int | None = None
    counterparty_name: str | None = None
    type_code: str | None = None
    tax_code: str | None = None


class ManueltBilagPrefillLine(BaseModel):
    account_number: str
    description: str | None = None
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    tax_code: str | None = None


class ManueltBilagPrefill(BaseModel):
    occurred_on: date | None = None
    description: str | None = None
    explanation: str | None = None
    lines: list[ManueltBilagPrefillLine] = Field(default_factory=list)


class SuggestedLink(BaseModel):
    """Verified internal Myntos page link accompanying an inline front-page answer."""

    href: str
    label: str
    description: str


class RouteDecision(BaseModel):
    kind: RouteActionKind
    href: str
    label: str
    summary: str
    ki_used: bool
    prompt: str | None = None
    answer: str | None = None
    thinking: str | None = None
    reads_books: bool = False
    links: list[SuggestedLink] = Field(default_factory=list)
    ki_level: loynd.Level | None = None
    notices: list[str] = Field(default_factory=list)
    tilbud: TilbudPrefill | None = None
    kontantstrom: KontantstromPrefill | None = None
    manuelt_bilag: ManueltBilagPrefill | None = None


@dataclass(frozen=True)
class RouteStreamEvent:
    """One streamed event yielded by :func:`stream_route_user_intent`."""

    kind: Literal["status", "thinking", "delta", "decision"]
    phase: Literal["leser_regnskapet", "tenker"] | None = None
    reads_books: bool = False
    text: str = ""
    decision: RouteDecision | None = None


# --- Company context helpers --------------------------------------------------------


async def _company_cashflow_types(
    db: AsyncSession, company: Company, on_date: date
) -> tuple[list[CashFlowType], bool]:
    """Active cash-flow types for this company, matching ``GET …/cashflow/types``."""
    registered = vatstatus.registered_on(company, on_date)
    segments = landbruk.segments_for(company)
    active_accounts = set(
        await db.scalars(
            select(Account.account_number).where(
                Account.company_id == company.id, Account.is_active
            )
        )
    )
    if landbruk.SEGMENT in segments:
        known = set(
            await db.scalars(select(Account.account_number).where(Account.company_id == company.id))
        )
        for seed in LANDBRUK_ACCOUNTS:
            if seed.number not in known:
                active_accounts.add(seed.number)

    allowed: list[CashFlowType] = []
    for entry in types_for(segments=segments):
        if entry.account_number not in active_accounts:
            continue
        if not registered and entry.code in vatstatus.REGISTERED_ONLY_TYPES:
            continue
        allowed.append(entry)
    return allowed, registered


async def _active_account_numbers(db: AsyncSession, company: Company) -> set[str]:
    return set(
        await db.scalars(
            select(Account.account_number).where(
                Account.company_id == company.id, Account.is_active
            )
        )
    )


def _match_party_by_name(parties: Sequence[Party], raw_name: str | None) -> Party | None:
    """Case-insensitive exact or unambiguous substring match against the company's parties."""
    if not raw_name or not raw_name.strip():
        return None
    needle = _norm(raw_name)
    if len(needle) < 2:
        return None
    exact = [p for p in parties if _norm(p.name) == needle]
    if len(exact) == 1:
        return exact[0]
    contains = [p for p in parties if needle in _norm(p.name) or _norm(p.name) in needle]
    if len(contains) == 1:
        return contains[0]
    return None


def _norm(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).lower().split())


# --- LLM prompt and response parsing ------------------------------------------------


def build_router_system_prompt(
    *,
    today: date,
    cashflow_types: Sequence[CashFlowType],
) -> str:
    """Compact prompt that asks the model for one strict JSON routing decision (nb or en)."""
    route_lines = "\n".join(
        f"- {route.id}: {route.label} ({route.href}) — {route.description}" for route in APP_ROUTES
    )
    type_lines = "\n".join(
        f"- {t.code} ({t.direction.value}): {t.label}" for t in cashflow_types[:45]
    )
    return (
        "Du er rutevelgeren på forsiden til Myntos, et norsk regnskapsprogram. "
        "Brukeren kan skrive på norsk eller engelsk (Norwegian or English). "
        f"Dagens dato er {today.isoformat()}.\n"
        "Brukeren har skrevet hva de trenger hjelp med. Svar KUN med ett gyldig JSON-objekt "
        "(ingen forklaring, ingen markdown utenfor JSON) som velger riktig handling:\n\n"
        'Velg en av disse verdiene for "kind":\n'
        '1. "inline_answer": Velg dette når brukeren stiller et spørsmål som kan besvares '
        "direkte ut fra regnskapet eller reglene (f.eks. «Er det noen frister som kommer?», "
        "«Har jeg ubetalte fakturaer?», «Hva skylder jeg i mva?», «Hvor mye har vi tjent i år?», "
        '«Hvordan fører jeg utlegg?»). Sett også valgfri "route_id" til den mest relevante siden '
        'fra listen under (f.eks. "frister", "mva", "faktura") så brukeren får en lenke dit.\n'
        '2. "ki_chat": Velg dette når brukeren ber om grafer, diagrammer, visuelle oversikter '
        "eller en dypere flerstegs analyse.\n"
        '3. "faktura_fyll": Brukeren vil lage/sende en faktura OG har med detaljer som kunde, '
        "beløp, timer, vare/tjeneste eller en innlimt kunde-e-post. (Hvis de bare vil åpne "
        'fakturasiden eller lage ny faktura uten detaljer, bruk "navigate" med "faktura" '
        'eller "faktura_ny".)\n'
        '4. "tilbud_fyll": Brukeren vil lage et tilbud eller en ordrebekreftelse OG har med '
        'detaljer (kunde, beløp eller linjer). Sett også "quote_kind" til "tilbud" eller '
        '"ordrebekreftelse".\n'
        '5. "kontantstrom_fyll": Brukeren vil føre en konkret betaling, utgift, kvittering '
        "eller inntekt OG oppgir detaljer (f.eks. beløp, leverandør/kunde eller hva det gjaldt). "
        'Fyll ut objektet "kontantstrom" med: "direction" ("inn" eller "ut"), '
        '"description" (kort tekst), "gross_amount" (tallstreng inkl. mva, f.eks. "499.00"), '
        '"occurred_on" (YYYY-MM-DD hvis nevnt, ellers null), "counterparty_name" (hvis nevnt), '
        'og "type_code" (kun fra listen under, eller null).\n'
        '6. "manuelt_bilag_fyll": Brukeren vil føre et manuelt bilag eller en ompostering '
        'mellom konkrete kontoer med beløp. Fyll ut objektet "manuelt_bilag" med '
        '"occurred_on" (YYYY-MM-DD), "description", "explanation", og "lines" '
        '(liste med {"account_number", "description", "debit", "credit"} som balanserer).\n'
        '7. "navigate": Brukeren vil åpne en bestemt side, modul eller innstilling direkte '
        "(uten å stille et spørsmål — f.eks. levere mva-melding, avstemme bank, kjøre lønn, "
        "flytte fra Fiken, endre bankkonto, invitere kollega, se bilag, åpne KI-revisor). Sett "
        '"route_id" til en nøkkel fra listen under.\n\n'
        "Tilgjengelige sider (route_id):\n"
        f"{route_lines}\n\n"
        "Tilgjengelige typer for kontantstrøm (type_code):\n"
        f"{type_lines}\n"
    )


def parse_llm_json(raw: str) -> dict[str, Any] | None:
    """Extract the first JSON object from a model answer; never raises."""
    text = raw.strip()
    if not text:
        return None
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _parse_iso_date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _parse_positive_money(value: object) -> Decimal | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        raw = str(value)
    elif isinstance(value, str):
        raw = value.strip()
    else:
        return None
    parsed = parse_amount(raw)
    if parsed is None or parsed <= ZERO:
        return None
    return quantize_money(parsed)


def _parse_non_negative_money(value: object) -> Decimal:
    if value is None or value == "":
        return ZERO
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        raw = str(value)
    elif isinstance(value, str):
        raw = value.strip()
    else:
        return ZERO
    parsed = parse_amount(raw)
    if parsed is None or parsed < ZERO:
        return ZERO
    return quantize_money(parsed)


# --- Deterministic fallback classifier ----------------------------------------------

_CHART_OR_VISUAL_RE = re.compile(
    r"(?i)\b(?:graf|grafer|diagram|diagrammer|kakediagram|søylediagram|linjediagram|"
    r"chart|charts|graph|graphs|plot)\b"
)
_EXPLICIT_NAV_RE = re.compile(
    r"(?i)^\s*(?:åpne|gå\s+til|ta\s+meg\s+til|send\s+meg\s+til|naviger\s+til|"
    r"open|go\s+to|take\s+me\s+to)\s+"
)
_DIRECT_QUESTION_RE = re.compile(
    r"(?i)(?:\?\s*$|\b(?:er\s+det|finnes\s+det|har\s+(?:jeg|vi)|"
    r"når\s+(?:er|må|skal|forfaller)|hva\s+(?:er|må|skal|skylder|har|brukte|koster)|"
    r"hvor\s+(?:mye|mange|finner)|hvilke|hvilken|hvordan|"
    r"kan\s+(?:jeg|vi)\s+(?:se|få|føre|trekke|fradragsføre|levere|betale)|"
    r"må\s+(?:jeg|vi)|trenger\s+(?:jeg|vi)|stemmer\s+det|"
    r"are\s+there|is\s+there|do\s+(?:i|we)|when\s+(?:is|are|do)|"
    r"what\s+(?:is|are|do|did)|how\s+(?:much|many|do)|which)\b)"
)
_DEADLINE_QUESTION_RE = re.compile(
    r"(?i)\b(?:frist|frister|forfallsdatoer|innleveringsfrist|deadline|deadlines)\b"
)
_ENGLISH_QUESTION_RE = re.compile(
    r"(?i)\b(?:what|when|which|how\s+much|how\s+do|are\s+there|is\s+there|"
    r"do\s+i|do\s+we|deadlines?|unpaid|invoices?|expenses?|revenue|profit)\b"
)
_FORM_ACTION_VERB_RE = re.compile(
    r"(?i)\b(?:lag|lage|opprett|opprette|send|sende|skriv|skrive|fakturere|fakturer|"
    r"registrer|registrere|før|føre|flytt|flytte|omposter|ompostere|"
    r"create|make|send|write|record|move)\b"
)
_INTERNAL_MD_LINK_RE = re.compile(r"\[[^\]]+\]\((/[a-z0-9/?#=&_-]+)\)")

_ANALYSIS_OR_QUESTION_RE = re.compile(
    r"(?i)(?:\b(?:graf|grafer|diagram|diagrammer|kakediagram|søylediagram|linjediagram|"
    r"analyse|analyser|analysere|sammenlign|sammenligne|utvikling|trend|trender|"
    r"hvor\s+mye|hvilke|hvilken|hvordan\s+går|når\s+er|forklar|oppsummer|oppsummering|"
    r"største\s+kostnad|største\s+utgift|hva\s+brukte|hva\s+har\s+vi\s+brukt|"
    r"hva\s+skylder|hva\s+er\s+(?:resultatet|omsetningen|balansen|mva|overskuddet)|"
    r"chart|charts|graph|graphs|analyze|compare|comparison|summary|summarize|explain|"
    r"how\s+much|what\s+is)\b|\?\s*$)"
)
_EXPLICIT_ANALYSE_PAGE_RE = re.compile(
    r"(?i)\b(?:ki[\s-]*revisor|analysesiden|analyse-siden|åpne\s+analyse|gå\s+til\s+analyse)\b"
)
_AMOUNT_RE = re.compile(
    r"(?i)(?:(?:\b(?:på|for|kr|nok)\s*)?(\d{1,3}(?:[\s.]\d{3})+|\d+)(?:[,.](\d{1,2}))?\s*(?:kr|nok|kroner)\b|"
    r"\b(?:kr|nok)\s*(\d{1,3}(?:[\s.]\d{3})+|\d+)(?:[,.](\d{1,2}))?\b|"
    r"\b(\d+(?:[,.]\d{1,2})?)\s*(?:timer|time|hours|hour|stk)\b)"
)
_FAKTURA_WORD_RE = re.compile(
    r"(?i)\b(?:faktura|fakturautkast|fakturer|fakturere|invoice|invoices)\b"
)
_TILBUD_WORD_RE = re.compile(
    r"(?i)\b(?:tilbud|tilbudsutkast|pristilbud|ordrebekreftelse|quote|quotes|order\s+confirmation)\b"
)
_MANUAL_ACCOUNTS_RE = re.compile(
    r"(?i)\b(?:fra|from)\s+(?:konto\s+|account\s+)?([1-8]\d{3})\s+(?:til|to)\s+(?:konto\s+|account\s+)?([1-8]\d{3})\b"
)
_PAYMENT_DETAIL_RE = re.compile(
    r"(?i)\b(?:betalte|kjøpte|handlet|fikk\s+inn|mottok|utgift|utbetaling|innbetaling|"
    r"kvittering|før\s+(?:en\s+)?(?:betaling|utgift|inntekt|kvittering)|"
    r"registrer\s+(?:en\s+)?(?:betaling|utgift|inntekt)|"
    r"paid|bought|expense|receipt|record\s+(?:a\s+)?(?:payment|expense|income))\b"
)
_INCOME_HINT_RE = re.compile(
    r"(?i)\b(?:fikk\s+inn|mottok|inntekt|salg|penger\s+inn|received|income|sale)\b"
)
_NAV_VERBS_RE = re.compile(r"(?i)^\s*(?:åpne|gå\s+til|vis|se|ta\s+meg\s+til|finn|open|go\s+to)\s+")


def is_direct_question(text: str) -> bool:
    """Whether ``text`` asks a factual/status/how-to question answerable inline on ``/``.

    Explicitly excludes chart/graph requests (which belong in ``/ki/`` chat),
    imperative navigation commands («åpne frister», «gå til mva»), and concrete
    form-fill requests («kan du sende faktura til Nordlys AS på 15 000 kr?»).
    """
    cleaned = text.strip()
    if not cleaned:
        return False
    if _CHART_OR_VISUAL_RE.search(cleaned):
        return False
    if _EXPLICIT_ANALYSE_PAGE_RE.search(cleaned):
        return False
    if _EXPLICIT_NAV_RE.search(cleaned) and not cleaned.endswith("?"):
        return False
    if _DIRECT_QUESTION_RE.search(cleaned) is None:
        return False
    # «Kan du sende faktura til X på 15 000 kr?» is a form-fill request, not a Q&A.
    if (
        (_FAKTURA_WORD_RE.search(cleaned) or _TILBUD_WORD_RE.search(cleaned))
        and _has_invoice_details(cleaned)
        and _FORM_ACTION_VERB_RE.search(cleaned)
    ):
        return False
    return not (_MANUAL_ACCOUNTS_RE.search(cleaned) and _extract_first_amount(cleaned) is not None)


def _effective_language(text: str, request_language: Language) -> Language:
    if request_language == "en":
        return "en"
    if _ENGLISH_QUESTION_RE.search(text) and not re.search(r"[æøåÆØÅ]", text):
        return "en"
    return "nb"


def _to_suggested_link(route: AppRoute) -> SuggestedLink:
    return SuggestedLink(href=route.href, label=route.label, description=route.description)


_COMMON_QUESTION_ROUTE_IDS: tuple[str, ...] = (
    "frister",
    "mva",
    "faktura",
    "innkommende",
    "leverandorfaktura",
    "kontantstrom",
    "bilag",
    "regnskap",
    "analyse",
    "bank",
    "lonn",
    "amelding",
    "skattemelding",
    "reise",
)


def _suggested_routes_for_question(
    text: str,
    *,
    primary_route_id: str | None = None,
    answer: str | None = None,
) -> list[AppRoute]:
    """Pick 1-2 verified ``APP_ROUTES`` pages relevant to ``text`` and/or ``answer``."""
    picked: list[AppRoute] = []
    seen_hrefs: set[str] = set()

    def _add(route: AppRoute | None) -> None:
        if route is None or route.id == "ki" or route.href in seen_hrefs:
            return
        seen_hrefs.add(route.href)
        picked.append(route)

    if primary_route_id and primary_route_id in APP_ROUTES_BY_ID:
        _add(APP_ROUTES_BY_ID[primary_route_id])

    if answer:
        for raw_href in _INTERNAL_MD_LINK_RE.findall(answer):
            has_suffix = raw_href.endswith("/") or "?" in raw_href or "#" in raw_href
            normalized = raw_href if has_suffix else f"{raw_href}/"
            _add(APP_ROUTES_BY_HREF.get(normalized))

    norm = _norm(text)
    if _DEADLINE_QUESTION_RE.search(text):
        _add(APP_ROUTES_BY_ID["frister"])

    scored: list[tuple[int, AppRoute]] = []
    for route in APP_ROUTES:
        if route.id == "ki":
            continue
        score = _score_route(route, norm)
        if score >= 120:
            scored.append((score, route))
    scored.sort(key=lambda item: item[0], reverse=True)
    for _, route in scored[:2]:
        _add(route)

    return picked[:2]


def _extract_first_amount(text: str) -> Decimal | None:
    m = _AMOUNT_RE.search(text)
    if m is None:
        return None
    if m.group(1):
        whole = re.sub(r"[\s.]", "", m.group(1))
        frac = m.group(2) or "00"
        return _parse_positive_money(f"{whole}.{frac}")
    if m.group(3):
        whole = re.sub(r"[\s.]", "", m.group(3))
        frac = m.group(4) or "00"
        return _parse_positive_money(f"{whole}.{frac}")
    return None


def _has_invoice_details(text: str) -> bool:
    if _AMOUNT_RE.search(text) is not None:
        return True
    if re.search(r"(?i)\b(?:til|to)\s+[a-zæøå0-9][a-zæøå0-9\s.&-]{2,}", text) is not None:
        # Exclude bare «gå til faktura» / «go to invoice»
        stripped = re.sub(
            r"(?i)\b(?:gå|ta\s+meg|send\s+meg|go|take\s+me)\s+(?:til|to)\s+(?:faktura\w*|invoices?|tilbud\w*|quotes?)",
            "",
            text,
        )
        if re.search(r"(?i)\b(?:til|to)\s+[a-zæøå0-9]", stripped) is not None:
            return True
    if "@" in text or re.search(r"\b\d{9}\b", text):
        return True
    return len(text.splitlines()) >= 3


def _score_route(route: AppRoute, norm_text: str) -> int:
    score = 0
    label = _norm(route.label)
    if label == norm_text:
        return 1000
    if len(label) >= 4 and label in norm_text:
        score += 200 + len(label)
    for kw in route.keywords:
        nkw = _norm(kw)
        if nkw == norm_text:
            return 900
        # Word-boundary match avoids matching «ki» inside «kilde» or «ib» inside «tilbud».
        if re.search(rf"(?<!\w){re.escape(nkw)}(?!\w)", norm_text):
            score += 120 + len(nkw) * 3
    return score


def _navigate_decision(route: AppRoute, *, ki_used: bool) -> RouteDecision:
    return RouteDecision(
        kind="navigate",
        href=route.href,
        label=route.label,
        summary=f"Åpner {route.label} …",
        ki_used=ki_used,
    )


def _ki_chat_decision(text: str, *, ki_used: bool) -> RouteDecision:
    return RouteDecision(
        kind="ki_chat",
        href="/ki/",
        label="KI-chat",
        summary="Åpner KI-chat med spørsmålet ditt …",
        ki_used=ki_used,
        prompt=text.strip(),
    )


def classify_deterministically(
    text: str,
    *,
    today: date,
    active_accounts: set[str],
    parties: Sequence[Party],
    cashflow_types: Sequence[CashFlowType],
    vat_registered: bool,
) -> RouteDecision:
    """Fast rule-based routing used as fallback when no model answers or output is unusable."""
    cleaned = text.strip()
    norm = _norm(cleaned)

    # 1. Explicit Analyse / KI-revisor page request beats general «analyse» -> chat.
    if _EXPLICIT_ANALYSE_PAGE_RE.search(cleaned):
        return _navigate_decision(APP_ROUTES_BY_ID["analyse"], ki_used=False)

    # 2. Invoice creation with details -> auto-fill /faktura/ directly.
    if _FAKTURA_WORD_RE.search(cleaned) and not _ANALYSIS_OR_QUESTION_RE.search(cleaned):
        if _has_invoice_details(cleaned):
            return RouteDecision(
                kind="faktura_fyll",
                href="/faktura/",
                label="Faktura",
                summary="Åpner Faktura og fyller ut utkastet …",
                ki_used=False,
                prompt=cleaned,
            )
        if re.search(r"(?i)\b(?:ny|lag|opprett|send|skriv)\b", cleaned):
            return _navigate_decision(APP_ROUTES_BY_ID["faktura_ny"], ki_used=False)
        return _navigate_decision(APP_ROUTES_BY_ID["faktura"], ki_used=False)

    # 3. Quote / order confirmation with details -> /tilbud/.
    if _TILBUD_WORD_RE.search(cleaned) and not _ANALYSIS_OR_QUESTION_RE.search(cleaned):
        if _has_invoice_details(cleaned):
            quote_kind: QuotePrefillKind = (
                "ordrebekreftelse" if "ordrebekreftelse" in norm else "tilbud"
            )
            amount = _extract_first_amount(cleaned)
            buyer_match = re.search(r"(?i)\btil\s+([^,.;\n]+?)(?:\s+(?:på|for)\s+\d|\s*$)", cleaned)
            buyer_name = buyer_match.group(1).strip() if buyer_match else None
            matched_party = _match_party_by_name(
                [p for p in parties if p.party_type == PartyType.KUNDE], buyer_name
            )
            default_tax = "3" if vat_registered else "0"
            lines = (
                [
                    TilbudPrefillLine(
                        description=cleaned[:120],
                        quantity=Decimal("1"),
                        unit_code="EA",
                        unit_price=amount,
                        tax_code=default_tax,
                    )
                ]
                if amount is not None
                else []
            )
            return RouteDecision(
                kind="tilbud_fyll",
                href="/tilbud/",
                label="Tilbud og ordre",
                summary="Åpner Tilbud og fyller ut utkastet …",
                ki_used=False,
                prompt=cleaned,
                tilbud=TilbudPrefill(
                    quote_kind=quote_kind,
                    party_id=matched_party.id if matched_party else None,
                    buyer_name=buyer_name if matched_party is None else matched_party.name,
                    lines=lines,
                ),
            )
        return _navigate_decision(APP_ROUTES_BY_ID["tilbud"], ki_used=False)

    # 4. Manual voucher reallocation between two accounts («flytt 2 500 kr fra 6800 til 6810»).
    acct_match = _MANUAL_ACCOUNTS_RE.search(cleaned)
    if acct_match is not None:
        from_acct, to_acct = acct_match.group(1), acct_match.group(2)
        amount = _extract_first_amount(cleaned)
        if amount is not None and from_acct in active_accounts and to_acct in active_accounts:
            return RouteDecision(
                kind="manuelt_bilag_fyll",
                href="/manuelt-bilag/",
                label="Manuelt bilag",
                summary="Åpner Manuelt bilag og fyller ut linjene …",
                ki_used=False,
                prompt=cleaned,
                manuelt_bilag=ManueltBilagPrefill(
                    occurred_on=today,
                    description=f"Ompostering fra {from_acct} til {to_acct}",
                    explanation=cleaned[:400],
                    lines=[
                        ManueltBilagPrefillLine(
                            account_number=to_acct,
                            description=f"Fra konto {from_acct}",
                            debit=amount,
                            credit=ZERO,
                        ),
                        ManueltBilagPrefillLine(
                            account_number=from_acct,
                            description=f"Til konto {to_acct}",
                            debit=ZERO,
                            credit=amount,
                        ),
                    ],
                ),
            )

    # 5. Analysis, graphs, charts, or open questions -> /ki/ chat.
    if _ANALYSIS_OR_QUESTION_RE.search(cleaned):
        return _ki_chat_decision(cleaned, ki_used=False)

    # 6. Payment / expense / income with a concrete amount -> /kontantstrom/ prefill.
    amount = _extract_first_amount(cleaned)
    if amount is not None and _PAYMENT_DETAIL_RE.search(cleaned):
        direction: Literal["inn", "ut"] = "inn" if _INCOME_HINT_RE.search(cleaned) else "ut"
        matched_party = next((p for p in parties if _norm(p.name) in norm), None)
        prefill = _build_kontantstrom_prefill(
            raw={
                "direction": direction,
                "description": cleaned[:200],
                "gross_amount": str(amount),
                "occurred_on": today.isoformat(),
                "counterparty_name": matched_party.name if matched_party else None,
            },
            parties=parties,
            cashflow_types=cashflow_types,
            vat_registered=vat_registered,
        )
        return RouteDecision(
            kind="kontantstrom_fyll",
            href="/kontantstrom/",
            label="Betaling og bilag",
            summary="Åpner Kontantstrøm og fyller ut betalingen …",
            ki_used=False,
            prompt=cleaned,
            kontantstrom=prefill,
        )

    # 7. Direct route match from curated catalogue.
    best_route: AppRoute | None = None
    best_score = 0
    for route in APP_ROUTES:
        score = _score_route(route, norm)
        if score > best_score:
            best_score = score
            best_route = route
    if best_route is not None and best_score >= 120:
        # Bare «ki» / «ki-chat» navigates cleanly without sending «ki» as a question.
        if best_route.id == "ki" and len(norm.split()) <= 3:
            return _navigate_decision(best_route, ki_used=False)
        if best_route.id != "ki":
            return _navigate_decision(best_route, ki_used=False)

    # 8. Anything open-ended goes to /ki/ chat so the AI actually answers it.
    return _ki_chat_decision(cleaned, ki_used=False)


# --- Hydrating and validating LLM outputs -------------------------------------------


def _build_kontantstrom_prefill(
    *,
    raw: dict[str, Any],
    parties: Sequence[Party],
    cashflow_types: Sequence[CashFlowType],
    vat_registered: bool,
) -> KontantstromPrefill:
    types_by_code = {t.code: t for t in cashflow_types}
    raw_type = raw.get("type_code")
    chosen_type = types_by_code.get(raw_type) if isinstance(raw_type, str) else None

    raw_dir = raw.get("direction")
    direction: Literal["inn", "ut"] | None = raw_dir if raw_dir in ("inn", "ut") else None
    if chosen_type is not None:
        if direction is None:
            direction = "inn" if chosen_type.direction is CashFlowDirection.INN else "ut"
        elif (direction == "inn" and chosen_type.direction is not CashFlowDirection.INN) or (
            direction == "ut" and chosen_type.direction is not CashFlowDirection.UT
        ):
            # Never pair an outgoing type with an incoming direction or vice versa.
            chosen_type = None

    tax_code: str | None = None
    if chosen_type is not None:
        tax_code = vatstatus.default_tax_code(chosen_type.default_tax_code, vat_registered)

    desc_raw = raw.get("description")
    description = desc_raw.strip()[:255] if isinstance(desc_raw, str) and desc_raw.strip() else None

    counterparty_raw = raw.get("counterparty_name")
    counterparty_name = (
        counterparty_raw.strip()[:255]
        if isinstance(counterparty_raw, str) and counterparty_raw.strip()
        else None
    )
    matched_party = _match_party_by_name(parties, counterparty_name)

    return KontantstromPrefill(
        direction=direction,
        description=description,
        gross_amount=_parse_positive_money(raw.get("gross_amount")),
        occurred_on=_parse_iso_date(raw.get("occurred_on")),
        party_id=matched_party.id if matched_party is not None else None,
        counterparty_name=matched_party.name if matched_party is not None else counterparty_name,
        type_code=chosen_type.code if chosen_type is not None else None,
        tax_code=tax_code,
    )


def _build_manuelt_bilag_prefill(
    *,
    raw: dict[str, Any],
    today: date,
    active_accounts: set[str],
    allowed_tax_codes: set[str],
) -> ManueltBilagPrefill | None:
    raw_lines = raw.get("lines")
    if not isinstance(raw_lines, list):
        return None
    lines: list[ManueltBilagPrefillLine] = []
    for item in raw_lines[:20]:
        if not isinstance(item, dict):
            continue
        acct = str(item.get("account_number", "")).strip()
        if acct not in active_accounts:
            continue
        debit = _parse_non_negative_money(item.get("debit"))
        credit = _parse_non_negative_money(item.get("credit"))
        if debit == ZERO and credit == ZERO:
            continue
        if debit > ZERO and credit > ZERO:
            # A journal row carries either debit or credit, never both.
            continue
        raw_desc = item.get("description")
        line_desc = (
            raw_desc.strip()[:255] if isinstance(raw_desc, str) and raw_desc.strip() else None
        )
        raw_tax = item.get("tax_code")
        tax = (
            str(raw_tax).strip()
            if isinstance(raw_tax, str) and str(raw_tax).strip() in allowed_tax_codes
            else None
        )
        lines.append(
            ManueltBilagPrefillLine(
                account_number=acct,
                description=line_desc,
                debit=debit,
                credit=credit,
                tax_code=tax,
            )
        )
    if len(lines) < 2:
        return None
    raw_desc = raw.get("description")
    raw_expl = raw.get("explanation")
    return ManueltBilagPrefill(
        occurred_on=_parse_iso_date(raw.get("occurred_on")) or today,
        description=raw_desc.strip()[:255]
        if isinstance(raw_desc, str) and raw_desc.strip()
        else None,
        explanation=raw_expl.strip()[:2000]
        if isinstance(raw_expl, str) and raw_expl.strip()
        else None,
        lines=lines,
    )


async def _draft_tilbud_prefill(
    db: AsyncSession,
    *,
    company: Company,
    text: str,
    quote_kind: QuotePrefillKind,
    today: date,
    ask: Callable[..., Awaitable[str]],
) -> TilbudPrefill:
    """Reuse the invoice drafting engine to extract a grounded quote / order draft."""
    registered = vatstatus.registered_on(company, today)
    allowed = tuple(code for code in SALES_TAX_OPTIONS_BY_CODE if registered or code == "0")
    proposal = await drafting.draft_invoice(
        text,
        ask=ask,
        today=today,
        allowed_tax_codes=allowed,
        seller_orgnr=company.orgnr,
        seller_name=company.name,
    )
    customers = await list_parties(db, company=company, party_type=PartyType.KUNDE)
    header = proposal.header
    warnings = list(proposal.header_warnings)
    party, _how, said = drafting.match_customer(
        customers, name=header.buyer_name, orgnr=header.buyer_orgnr
    )
    warnings.extend(said)

    orgnr = header.buyer_orgnr
    if (
        party is None
        and orgnr is None
        and not said
        and header.buyer_name is not None
        and drafting.names_a_registered_unit(header.buyer_name)
    ):
        try:
            units = await brreg.search_by_name(header.buyer_name)
            unit, told = drafting.match_register(header.buyer_name, units)
            orgnr = unit.orgnr if unit is not None else None
            warnings.extend(told)
        except brreg.BrregError:
            pass

    if proposal.lines:
        warnings.extend(proposal.warnings)

    business: bool | None = None
    if party is not None:
        business = party.orgnr is not None
    elif orgnr is not None:
        business = True

    return TilbudPrefill(
        quote_kind=quote_kind,
        party_id=party.id if party is not None else None,
        buyer_name=party.name if party is not None else header.buyer_name,
        buyer_orgnr=party.orgnr if party is not None else orgnr,
        buyer_address_line=header.buyer_address_line,
        buyer_postal_code=header.buyer_postal_code,
        buyer_city=header.buyer_city,
        buyer_is_business=business,
        buyer_reference=header.buyer_reference,
        delivery_date=header.delivery_date,
        valid_until=header.due_date if quote_kind == "tilbud" else None,
        lines=[
            TilbudPrefillLine(
                description=line.description,
                quantity=line.quantity,
                unit_code=line.unit_code,
                unit_price=line.unit_price,
                tax_code=line.tax_code,
            )
            for line in proposal.lines
        ],
        warnings=warnings,
    )


async def _answer_inline_question(
    db: AsyncSession,
    *,
    company: Company,
    text: str,
    today: date,
    answer_model: loynd.Model | None,
    language: Language = "nb",
    primary_route_id: str | None = None,
    party_names: Sequence[str] = (),
) -> RouteDecision:
    """Answer a front-page question directly and attach verified Myntos page link(s).

    Uses ``answer_model`` when configured, grounded in the company's live books
    snapshot only when :func:`chat_context.question_needs_books` is True (otherwise
    pure statutory rules and Kontohjelp). Falls back cleanly to a deterministic
    deadlines summary for deadline questions when no model responds, or to
    ``ki_chat`` for other open questions.
    """
    lang = _effective_language(text, language)
    candidate_routes = _suggested_routes_for_question(text, primary_route_id=primary_route_id)
    prompt_routes = candidate_routes or [
        APP_ROUTES_BY_ID[rid] for rid in _COMMON_QUESTION_ROUTE_IDS if rid in APP_ROUTES_BY_ID
    ]
    reads_books = chat_context.question_needs_books(text, party_names=party_names)

    if answer_model is not None:
        system_prompt = await chat_context.build_quick_answer_prompt(
            db,
            company=company,
            question=text,
            today=today,
            language=lang,
            suggested_pages=[(r.href, r.label, r.description) for r in prompt_routes],
            include_books=reads_books,
            party_names=party_names,
        )
        try:
            raw_answer = await answer_model.complete(
                system=system_prompt,
                prompt=text,
                max_tokens=_INLINE_ANSWER_MAX_TOKENS,
            )
            cleaned_answer = chat_charts.clean_markdown(raw_answer)
            if cleaned_answer:
                final_routes = _suggested_routes_for_question(
                    text, primary_route_id=primary_route_id, answer=cleaned_answer
                )
                links = [_to_suggested_link(route) for route in final_routes]
                primary_href = links[0].href if links else "/ki/"
                primary_label = links[0].label if links else "KI-chat"
                return RouteDecision(
                    kind="inline_answer",
                    href=primary_href,
                    label=primary_label,
                    summary="Answer ready." if lang == "en" else "Svar klart.",
                    ki_used=True,
                    prompt=text,
                    answer=cleaned_answer,
                    thinking=answer_model.last_thinking,
                    reads_books=reads_books,
                    links=links,
                )
        except loynd.LoyndError as error:
            if not error.logged and not isinstance(error, loynd.LoyndNotConfiguredError):
                logger.error(
                    "KI router inline answer failed (%s); falling back",
                    type(error).__name__,
                    exc_info=error,
                )

    if _DEADLINE_QUESTION_RE.search(text):
        entries = await chat_context.load_deadlines_with_status(db, company, today)
        det_answer = chat_context.format_deterministic_deadlines_answer(
            entries, today, language=lang
        )
        frister_route = APP_ROUTES_BY_ID["frister"]
        return RouteDecision(
            kind="inline_answer",
            href=frister_route.href,
            label=frister_route.label,
            summary="Answer ready." if lang == "en" else "Svar klart.",
            ki_used=False,
            prompt=text,
            answer=det_answer,
            reads_books=reads_books,
            links=[_to_suggested_link(frister_route)],
        )

    return _ki_chat_decision(text, ki_used=False)


async def _stream_inline_question(
    db: AsyncSession,
    *,
    company: Company,
    text: str,
    today: date,
    answer_model: loynd.Model | None,
    language: Language = "nb",
    primary_route_id: str | None = None,
    party_names: Sequence[str] = (),
) -> AsyncIterator[RouteStreamEvent]:
    """Stream status phases, thinking traces, and answer deltas for a front-page question."""
    lang = _effective_language(text, language)
    candidate_routes = _suggested_routes_for_question(text, primary_route_id=primary_route_id)
    prompt_routes = candidate_routes or [
        APP_ROUTES_BY_ID[rid] for rid in _COMMON_QUESTION_ROUTE_IDS if rid in APP_ROUTES_BY_ID
    ]
    reads_books = chat_context.question_needs_books(text, party_names=party_names)

    if answer_model is not None:
        if reads_books:
            yield RouteStreamEvent(kind="status", phase="leser_regnskapet", reads_books=True)
        system_prompt = await chat_context.build_quick_answer_prompt(
            db,
            company=company,
            question=text,
            today=today,
            language=lang,
            suggested_pages=[(r.href, r.label, r.description) for r in prompt_routes],
            include_books=reads_books,
            party_names=party_names,
        )
        yield RouteStreamEvent(kind="status", phase="tenker", reads_books=False)
        answer_parts: list[str] = []
        thinking_parts: list[str] = []
        thinking_len = 0
        max_thinking_chars = 24_000
        try:
            async for chunk in answer_model.stream_events(
                system=system_prompt,
                prompt=text,
                max_tokens=_INLINE_ANSWER_MAX_TOKENS,
            ):
                if chunk.kind == "reasoning":
                    if thinking_len < max_thinking_chars:
                        piece = chunk.text[: max_thinking_chars - thinking_len]
                        thinking_parts.append(piece)
                        thinking_len += len(piece)
                    yield RouteStreamEvent(kind="thinking", text=chunk.text)
                else:
                    answer_parts.append(chunk.text)
                    yield RouteStreamEvent(kind="delta", text=chunk.text)
            cleaned_answer = chat_charts.clean_markdown("".join(answer_parts))
            if cleaned_answer:
                final_routes = _suggested_routes_for_question(
                    text, primary_route_id=primary_route_id, answer=cleaned_answer
                )
                links = [_to_suggested_link(route) for route in final_routes]
                primary_href = links[0].href if links else "/ki/"
                primary_label = links[0].label if links else "KI-chat"
                thinking_text = "".join(thinking_parts).strip() or None
                yield RouteStreamEvent(
                    kind="decision",
                    decision=RouteDecision(
                        kind="inline_answer",
                        href=primary_href,
                        label=primary_label,
                        summary="Answer ready." if lang == "en" else "Svar klart.",
                        ki_used=True,
                        prompt=text,
                        answer=cleaned_answer,
                        thinking=thinking_text,
                        reads_books=reads_books,
                        links=links,
                    ),
                )
                return
        except loynd.LoyndError as error:
            if not error.logged and not isinstance(error, loynd.LoyndNotConfiguredError):
                logger.error(
                    "KI router streamed inline answer failed (%s); falling back",
                    type(error).__name__,
                )
            if answer_parts:
                # Stream broke after partial answer text already reached the browser.
                raise

    if _DEADLINE_QUESTION_RE.search(text):
        if reads_books:
            yield RouteStreamEvent(kind="status", phase="leser_regnskapet", reads_books=True)
        entries = await chat_context.load_deadlines_with_status(db, company, today)
        det_answer = chat_context.format_deterministic_deadlines_answer(
            entries, today, language=lang
        )
        frister_route = APP_ROUTES_BY_ID["frister"]
        yield RouteStreamEvent(
            kind="decision",
            decision=RouteDecision(
                kind="inline_answer",
                href=frister_route.href,
                label=frister_route.label,
                summary="Answer ready." if lang == "en" else "Svar klart.",
                ki_used=False,
                prompt=text,
                answer=det_answer,
                reads_books=reads_books,
                links=[_to_suggested_link(frister_route)],
            ),
        )
        return

    yield RouteStreamEvent(kind="decision", decision=_ki_chat_decision(text, ki_used=False))


async def _classify_non_direct_intent(
    db: AsyncSession,
    *,
    company: Company,
    cleaned: str,
    today: date,
    model: loynd.Model | None,
) -> tuple[RouteDecision | None, str | None, list[str]]:
    """Classify a non-direct prompt; returns ``(decision, primary_route_id, party_names)``.

    When ``decision`` is ``None``, the classifier chose ``inline_answer`` and the
    caller should answer the question (either non-streaming or streaming) with
    ``primary_route_id`` as the preferred page hint.
    """
    cashflow_types, vat_registered = await _company_cashflow_types(db, company, today)
    active_accounts = await _active_account_numbers(db, company)
    parties = await list_parties(db, company=company)
    party_names = [p.name for p in parties]
    raw_allowed = vatstatus.allowed_tax_codes(vat_registered)
    allowed_tax_codes = set(TAX_CODES_BY_CODE) if raw_allowed is None else set(raw_allowed)

    if model is None:
        return (
            classify_deterministically(
                cleaned,
                today=today,
                active_accounts=active_accounts,
                parties=parties,
                cashflow_types=cashflow_types,
                vat_registered=vat_registered,
            ),
            None,
            party_names,
        )

    system_prompt = build_router_system_prompt(today=today, cashflow_types=cashflow_types)
    try:
        raw_reply = await model.complete(
            system=system_prompt,
            prompt=cleaned,
            max_tokens=_ROUTER_MAX_TOKENS,
        )
    except loynd.LoyndError as error:
        if not error.logged and not isinstance(error, loynd.LoyndNotConfiguredError):
            logger.error(
                "KI router model failed (%s); falling back to deterministic routing",
                type(error).__name__,
                exc_info=error,
            )
        else:
            logger.info("KI router model unavailable; falling back to deterministic routing")
        return (
            classify_deterministically(
                cleaned,
                today=today,
                active_accounts=active_accounts,
                parties=parties,
                cashflow_types=cashflow_types,
                vat_registered=vat_registered,
            ),
            None,
            party_names,
        )

    parsed = parse_llm_json(raw_reply)
    if parsed is None:
        return (
            classify_deterministically(
                cleaned,
                today=today,
                active_accounts=active_accounts,
                parties=parties,
                cashflow_types=cashflow_types,
                vat_registered=vat_registered,
            ),
            None,
            party_names,
        )

    kind = parsed.get("kind")

    if kind == "inline_answer":
        raw_route_id = parsed.get("route_id")
        primary_id = raw_route_id if isinstance(raw_route_id, str) else None
        return None, primary_id, party_names

    if kind == "ki_chat":
        return _ki_chat_decision(cleaned, ki_used=True), None, party_names

    if kind == "faktura_fyll":
        return (
            RouteDecision(
                kind="faktura_fyll",
                href="/faktura/",
                label="Faktura",
                summary="Åpner Faktura og fyller ut utkastet …",
                ki_used=True,
                prompt=cleaned,
            ),
            None,
            party_names,
        )

    if kind == "tilbud_fyll":
        quote_kind: QuotePrefillKind = (
            "ordrebekreftelse"
            if parsed.get("quote_kind") == "ordrebekreftelse"
            or "ordrebekreftelse" in _norm(cleaned)
            else "tilbud"
        )
        try:
            tilbud_prefill = await _draft_tilbud_prefill(
                db,
                company=company,
                text=cleaned,
                quote_kind=quote_kind,
                today=today,
                ask=model.complete,
            )
        except loynd.LoyndError as error:
            if not error.logged and not isinstance(error, loynd.LoyndNotConfiguredError):
                logger.error(
                    "KI router quote prefill failed (%s)",
                    type(error).__name__,
                    exc_info=error,
                )
            tilbud_prefill = TilbudPrefill(quote_kind=quote_kind)
        return (
            RouteDecision(
                kind="tilbud_fyll",
                href="/tilbud/",
                label="Tilbud og ordre",
                summary="Åpner Tilbud og fyller ut utkastet …",
                ki_used=True,
                prompt=cleaned,
                tilbud=tilbud_prefill,
            ),
            None,
            party_names,
        )

    if kind == "kontantstrom_fyll":
        raw_cf = parsed.get("kontantstrom")
        if isinstance(raw_cf, dict):
            prefill = _build_kontantstrom_prefill(
                raw=raw_cf,
                parties=parties,
                cashflow_types=cashflow_types,
                vat_registered=vat_registered,
            )
            has_any = any(
                (
                    prefill.gross_amount is not None,
                    prefill.description is not None,
                    prefill.counterparty_name is not None,
                    prefill.type_code is not None,
                )
            )
            if has_any:
                return (
                    RouteDecision(
                        kind="kontantstrom_fyll",
                        href="/kontantstrom/",
                        label="Betaling og bilag",
                        summary="Åpner Kontantstrøm og fyller ut betalingen …",
                        ki_used=True,
                        prompt=cleaned,
                        kontantstrom=prefill,
                    ),
                    None,
                    party_names,
                )
            if prefill.direction == "inn":
                return (
                    _navigate_decision(APP_ROUTES_BY_ID["kontantstrom_inn"], ki_used=True),
                    None,
                    party_names,
                )
            if prefill.direction == "ut":
                return (
                    _navigate_decision(APP_ROUTES_BY_ID["kontantstrom_ut"], ki_used=True),
                    None,
                    party_names,
                )
        return (
            _navigate_decision(APP_ROUTES_BY_ID["kontantstrom"], ki_used=True),
            None,
            party_names,
        )

    if kind == "manuelt_bilag_fyll":
        raw_mb = parsed.get("manuelt_bilag")
        if isinstance(raw_mb, dict):
            mb_prefill = _build_manuelt_bilag_prefill(
                raw=raw_mb,
                today=today,
                active_accounts=active_accounts,
                allowed_tax_codes=allowed_tax_codes,
            )
            if mb_prefill is not None:
                return (
                    RouteDecision(
                        kind="manuelt_bilag_fyll",
                        href="/manuelt-bilag/",
                        label="Manuelt bilag",
                        summary="Åpner Manuelt bilag og fyller ut linjene …",
                        ki_used=True,
                        prompt=cleaned,
                        manuelt_bilag=mb_prefill,
                    ),
                    None,
                    party_names,
                )
        return (
            _navigate_decision(APP_ROUTES_BY_ID["manuelt_bilag"], ki_used=True),
            None,
            party_names,
        )

    if kind == "navigate":
        route_id = parsed.get("route_id")
        if isinstance(route_id, str) and route_id in APP_ROUTES_BY_ID:
            return _navigate_decision(APP_ROUTES_BY_ID[route_id], ki_used=True), None, party_names

    return (
        classify_deterministically(
            cleaned,
            today=today,
            active_accounts=active_accounts,
            parties=parties,
            cashflow_types=cashflow_types,
            vat_registered=vat_registered,
        ),
        None,
        party_names,
    )


async def route_user_intent(
    db: AsyncSession,
    *,
    company: Company,
    text: str,
    today: date,
    model: loynd.Model | None,
    answer_model: loynd.Model | None = None,
    language: Language = "nb",
    party_names: Sequence[str] = (),
) -> RouteDecision:
    """Classify a front-page prompt and either answer directly or prepare navigation/prefill."""
    cleaned = text.strip()[:MAX_ROUTER_TEXT_CHARS]
    effective_answer_model = answer_model if answer_model is not None else model

    # Fast path for direct questions («Er det noen frister som kommer?»,
    # «Har jeg ubetalte fakturaer?», «Hva skylder jeg i mva?»): skip the extra
    # JSON classification round-trip and answer directly with verified page links.
    if is_direct_question(cleaned):
        return await _answer_inline_question(
            db,
            company=company,
            text=cleaned,
            today=today,
            answer_model=effective_answer_model,
            language=language,
            party_names=party_names,
        )

    decision, primary_id, loaded_parties = await _classify_non_direct_intent(
        db, company=company, cleaned=cleaned, today=today, model=model
    )
    if decision is not None:
        return decision
    return await _answer_inline_question(
        db,
        company=company,
        text=cleaned,
        today=today,
        answer_model=effective_answer_model,
        language=language,
        primary_route_id=primary_id,
        party_names=party_names or loaded_parties,
    )


async def stream_route_user_intent(
    db: AsyncSession,
    *,
    company: Company,
    text: str,
    today: date,
    model: loynd.Model | None,
    answer_model: loynd.Model | None = None,
    language: Language = "nb",
    party_names: Sequence[str] = (),
) -> AsyncIterator[RouteStreamEvent]:
    """Streaming counterpart of :func:`route_user_intent` for ``POST …/ki/ruter/strom``."""
    cleaned = text.strip()[:MAX_ROUTER_TEXT_CHARS]
    effective_answer_model = answer_model if answer_model is not None else model

    if is_direct_question(cleaned):
        async for event in _stream_inline_question(
            db,
            company=company,
            text=cleaned,
            today=today,
            answer_model=effective_answer_model,
            language=language,
            party_names=party_names,
        ):
            yield event
        return

    yield RouteStreamEvent(kind="status", phase="tenker", reads_books=False)
    decision, primary_id, loaded_parties = await _classify_non_direct_intent(
        db, company=company, cleaned=cleaned, today=today, model=model
    )
    if decision is not None:
        yield RouteStreamEvent(kind="decision", decision=decision)
        return

    async for event in _stream_inline_question(
        db,
        company=company,
        text=cleaned,
        today=today,
        answer_model=effective_answer_model,
        language=language,
        primary_route_id=primary_id,
        party_names=party_names or loaded_parties,
    ):
        yield event
