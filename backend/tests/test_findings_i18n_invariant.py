"""Structural invariants and zero-PII leak-logging tests for English API findings."""

from __future__ import annotations

import ast
import logging
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from myntos.api.errors import UnhandledErrorMiddleware
from myntos.core import error_messages_en as em
from myntos.core.i18n import RequestLanguageMiddleware
from myntos.core.i18n_audit import (
    EnglishResponseAuditMiddleware,
    looks_like_untranslated_norwegian,
)
from myntos.domain.server_errors import recorder

_API_V1_ROOT = Path(__file__).resolve().parents[1] / "src" / "myntos" / "api" / "v1"

# Pydantic response models whose ``message`` field carries user-visible Norwegian
# system findings or warnings that MUST be localized when English is active.
_LOCALIZED_MESSAGE_MODELS = frozenset(
    {
        "FindingResponse",
        "PreviewWarningResponse",
        "AmeldingFindingResponse",
    }
)


def _calls_localize(node: ast.AST) -> bool:
    """Return True when ``node`` calls ``localize_text`` (directly or via conditional)."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            fn = sub.func
            if isinstance(fn, ast.Name) and fn.id in {"localize_text", "translate_error_detail"}:
                return True
            if isinstance(fn, ast.Attribute) and fn.attr in {
                "localize_text",
                "translate_error_detail",
            }:
                return True
    return False


def test_all_api_v1_finding_serializers_call_localize_text() -> None:
    """AST invariant: no API v1 finding/warning serializer may emit raw unlocalized text."""
    violations: list[str] = []
    for path in sorted(_API_V1_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn_name = (
                node.func.id
                if isinstance(node.func, ast.Name)
                else node.func.attr
                if isinstance(node.func, ast.Attribute)
                else None
            )
            if fn_name not in _LOCALIZED_MESSAGE_MODELS:
                continue
            for kw in node.keywords:
                if kw.arg == "message" and not _calls_localize(kw.value):
                    rel = path.relative_to(_API_V1_ROOT.parent.parent.parent)
                    violations.append(f"{rel}:{node.lineno} {fn_name}(message=...) not localized")
    assert violations == [], "Unlocalized API finding serializers:\n" + "\n".join(violations)


@pytest.mark.parametrize(
    "norwegian_sample",
    [
        # aarsregnskap/compute/findings.py
        "Myntos sender årsregnskap for AS og ASA. Selskapet er registrert som ENK.",
        "Regnskapsåret 2026 er ikke avsluttet ennå. Fullfør årsavslutningen på "
        "Årsavslutning-siden før årsregnskapet sendes til Regnskapsregisteret.",
        "Regnskapsperioden slutter 31.12.2026, som er fram i tid. Brønnøysundregistrene "
        "godtar ikke sluttdato fram i tid.",
        "Sum eiendeler (100000 kr) stemmer ikke med sum egenkapital og gjeld (99000 kr). "
        "Differanse: 1000 kr.",
        "Regnskapet for 2026 har ingen bokførte tall ennå.",
        "Oppgi dato for fastsettelse av årsregnskapet (generalforsamlingsdato) før "
        "innsending til Regnskapsregisteret.",
        "Fastsettelsesdato (15.12.2026) kan ikke være før regnskapsårets slutt (31.12.2026).",
        "Oppgi fullt navn på representant (minst 3 tegn) som bekrefter at årsregnskapet "
        "er fastsatt.",
        "Antall årsverk kan ikke være et negativt tall.",
        "Når det er oppgitt usikkerhet om fortsatt drift, må begrunnelsen beskrives i "
        "noten for regnskapsprinsipper.",
        "Aksjekapital i balansen er 10000 kr. Et AS har lovpålagt minstekrav på 30 000 kr "
        "i aksjekapital (aksjeloven § 3-1).",
        "Selskapet passerer en eller flere terskelverdier for fravalg av revisjon "
        "(7 mill. kr i driftsinntekter, 27 mill. kr i balansesum eller over 10 årsverk). "
        "Kontroller om revisjonsberetning må legges ved.",
        "Det finnes ingen tall for 2025 i Myntos. Hvis selskapet eksisterte i 2025, kan du "
        "hente fjorårstall fra Brønnøysundregistrene, importere XML eller CSV, eller fylle "
        "inn sammenligningstall manuelt før innsending (regnskapsloven § 6-6).",
        "Sum egenkapital er null eller negativ. Husk styrets handleplikt etter aksjeloven "
        "§ 3-5 og vurder om det er usikkerhet om fortsatt drift.",
        # periodisering/service/preview.py
        "Omklassifiseringen (2026-05-01) faller etter oppløsningsdatoen 31.03.2026.",
        "Termin 3 (2026-05-01) faller etter oppløsningsdatoen 31.03.2026.",
        "Selskapets første regnskapsår i Myntos er 2026, så termin 1 i 2025 kan ikke bokføres.",
        "Regnskapsåret 2025 er avsluttet. Bilag i 2025 kan ikke bokføres før året "
        "eventuelt gjenåpnes under Årsavslutning.",
        "Regnskapsåret 2027 er ikke åpnet ennå og åpnes automatisk når terminene i det "
        "året bokføres.",
        "Konto 1700 Forskuddsbetalt kostnad finnes ikke i kontoplanen ennå og blir lagt til "
        "automatisk når planen opprettes.",
        # arsoppgjor (closing, opening, buskap, uttak)
        "Regnskapsåret 2025 er allerede avsluttet.",
        "Regnskapsåret 2025 er ikke avsluttet. Årene avsluttes i rekkefølge, fordi "
        "egenkapitalen ved årets start kommer fra året før.",
        "Inngående balanse har ingen linjer.",
        "Linje 2 (konto 3000): konto 3000 er en resultatkonto (klasse 3-8) og hører ikke "
        "hjemme i inngående balanse. Bruk saldobalansen etter årsoppgjøret, eller importer "
        "årets bilag under «Tidligere program» (/tidligere-program/) hvis du bytter midt i året.",
        "Linje 1: konto 1499 finnes ikke i kontoplanen. Legg den til under Kontoplan først.",
        "Inngående linje 2: antallet kan ikke være negativ.",
        "Et aksjeselskap har ingen privatkonto: det eieren tar ut av selskapet er lønn, "
        "lån eller utbytte, og føres som det. Private uttak gjelder enkeltpersonforetak.",
        # anlegg & manuelt_bilag
        "Selskapet har ikke noe regnskapsår 2024 i Myntos.",
        "Registeret har ingen avskrivning å føre for 2025.",
        "Bilaget mangler tekst. Skriv kort hva det er, som «Avskrivning 2026».",
        "Linje 1 (konto 2700): mva føres ikke rett på 2700. Velg mva-kode på linjen det "
        "gjelder, så lager Myntos mva-linjen selv og mva-meldingen og kontoene stemmer med "
        "hverandre.",
        "Bilag 2026-0001 er allerede reversert eller rettet. Rett det nyeste bilaget i stedet.",
        # faktura date_checks, redate, mva etterfakturering
        "fakturadatoen (01.03.2026) er tidligere enn leveringsdatoen (10.03.2026). "
        "Salgsdokument med merverdiavgift kan som hovedregel ikke utstedes før levering",
        "ny fakturadato (10.03.2026) er den samme som dagens fakturadato. Velg en annen "
        "dato for å flytte fakturaen",
        "selskapet er ikke registrert i Merverdiavgiftsregisteret på 01.03.2026. "
        "Aktiver mva-registrering først",
        # skattemelding
        "Årets avskrivning er ikke ført under Anlegg. Næringsspesifikasjonen sender "
        "saldoene med den avskrivningen regnskapet har, så før den først.",
        "Konto 3000 Salgsinntekt har saldo, men ingen post i næringsspesifikasjonen. "
        "Velg posten under Kontoplan.",
        "Avslutt 2025 under Årsavslutning først. Næringsspesifikasjonen lages fra et "
        "avsluttet år, fordi det er avslutningen som fører skattekostnaden og flytter "
        "årets resultat til egenkapitalen.",
        "Myntos vet ikke om selskapet har revisor. Hent opplysningene fra Enhetsregisteret "
        "under Selskap, så ser Myntos det der. Det avgjør om revisoren skal bekrefte "
        "næringsspesifikasjonen før Skatteetaten behandler den.",
        # saft export + import + jobs
        "SAF-T Financial XML krever et 9-sifret organisasjonsnummer. Bruk portabel "
        "regnskapsdump (ZIP) eller Excel-eksport (.xlsx) i stedet.",
        "Konto 1920 har ingen næringsspesifikasjonskode for 2026.",
        "Hovedboken går ikke i null for 2026: debet 100.00 mot kredit 90.00.",
        "Venter på å lese filene",
        "Leser «export.xml» (1 av 2)",
        "Regnskapsåret 2025 er avsluttet i Myntos, og bilag kan bare føres i et åpent år.",
        "3 bilag i filen går ikke i null og kan ikke føres: 101, 102, 103. Ta ut filen på "
        "nytt; rett dem i det gamle programmet hvis det gjentar seg.",
        # saft & non-SAF-T wrapped job errors
        "«hovedbok.xlsx»: fant ingen gyldige bilagslinjer i filen.",
        "«eksport.csv»: fant ikke kolonnene for hovedbok/bilagsjournal i filen "
        "(trenger dato, konto og debet/kredit eller beløp).",
        "«tripletex.zip»: fant ingen bilagslinjer i Tripletex-eksporten "
        "(Kontospesifikasjon eller Bilagsoversikt).",
        "«skadet.zip» kan ikke åpnes som ZIP. Last den ned på nytt.",
        "Ingenting ble ført: Filene ble slettet etter 14 dager. Last dem opp på nytt.",
        "Regnskapet er ført, men ikke alle dokumentene i eksporten ble tatt vare på. "
        "Lageret for dokumenter svarte ikke. Prøv igjen om litt. "
        "Det som er tatt vare på, blir ikke lagt inn to ganger.",
        "Filen er regnskapet til org.nr. 987654325 (Annet Firma AS), ikke til Test AS. "
        "Velg riktig selskap, eller last ned filen for dette selskapet.",
    ],
)
def test_domain_findings_translate_cleanly_to_english(norwegian_sample: str) -> None:
    translated = em.localize_text(norwegian_sample, language="en")
    assert translated != norwegian_sample
    assert not looks_like_untranslated_norwegian(translated), (
        f"Translated finding still looks Norwegian: {translated!r}"
    )


def test_wrapped_unknown_norwegian_error_still_triggers_i18n_audit() -> None:
    """Recursive filename/job wrappers must never silently mask an untranslated Norwegian text."""
    root_myntos = logging.getLogger("myntos")
    had_handler = recorder.RECORDER in root_myntos.handlers
    if not had_handler:
        root_myntos.addHandler(recorder.RECORDER)
    recorder.RECORDER.take()
    try:
        unknown = "«ukjent.csv»: denne helt ukjente feilen finnes ikke i oversettelsen ennå."
        out = em.localize_text(unknown, language="en")
        assert out == unknown
        seen = recorder.RECORDER.take()
        assert len(seen) == 1
        assert "(localize_text)" in seen[0].template
    finally:
        recorder.RECORDER.take()
        if not had_handler:
            root_myntos.removeHandler(recorder.RECORDER)


def test_norwegian_detector_has_zero_false_positives_on_all_english_translations() -> None:
    """Every English value in error_messages_en + findings_en must pass clean."""
    false_positives: list[str] = []
    for english_val in em._EXACT_EN.values():
        if looks_like_untranslated_norwegian(english_val):
            false_positives.append(english_val)
    assert false_positives == [], "False positives on _EXACT_EN:\n" + "\n".join(false_positives)

    # Realistic English sentences carrying Norwegian proper nouns / statutory terms.
    benign_english = [
        "Company 'Ola og Kari fra Bergen AS' was not found.",
        "The Brønnøysund Register Centre rejected the submission.",
        "Tax expense has fractions of an øre.",
        "Account 1920 Bankinnskudd og kontanter is ready.",
        "Share class 01 (Ordinary shares) has no shareholders in 2026.",
        "Must be fixed before submitting RF-1086.",
    ]
    for sample in benign_english:
        assert not looks_like_untranslated_norwegian(sample), f"False positive on {sample!r}"


def test_norwegian_detector_catches_untranslated_and_half_translated_leaks() -> None:
    leaks = [
        "Share class 01 (Ordinære aksjer) har ingen aksjonærer i 2026. "
        "Skatteetaten krever minst ett underskjema ved innsending.",
        "Account 1700 Forskuddsbetalt kostnad finnes ikke i kontoplanen ennå.",
        "Regnskapsåret 2026 er ikke avsluttet ennå.",
        "Konto 3000 har saldo, men ingen post i næringsspesifikasjonen.",
    ]
    for leak in leaks:
        assert looks_like_untranslated_norwegian(leak), f"Missed leak: {leak!r}"


@pytest.mark.asyncio
async def test_english_response_audit_middleware_logs_zero_pii_and_deduplicates() -> None:
    """Unlocalized findings in English API responses land in RECORDER with zero PII."""
    probe_app = FastAPI()
    probe_app.add_middleware(EnglishResponseAuditMiddleware)
    probe_app.add_middleware(UnhandledErrorMiddleware)
    probe_app.add_middleware(RequestLanguageMiddleware)

    @probe_app.get("/api/v1/companies/{company_id}/unlocalized-demo")
    async def unlocalized_demo(company_id: int) -> dict[str, object]:
        return {
            "company_id": company_id,
            "company_name": "Selskapet har ingen ansatte i Bergen AS",
            "findings": [
                {
                    "severity": "feil",
                    "code": "demo_missing_account",
                    "message": "Konto 9876 for Hemmelig Kunde AS finnes ikke i kontoplanen.",
                }
            ],
        }

    @probe_app.get("/api/v1/companies/{company_id}/localized-miss-demo")
    async def localized_miss_demo(company_id: int) -> dict[str, object]:
        msg = em.localize_text(
            "Konto 9876 for Hemmelig Kunde AS har ingen gyldig gruppering i kontoplanen."
        )
        return {
            "company_id": company_id,
            "findings": [{"severity": "feil", "code": "demo_miss", "message": msg}],
        }

    @probe_app.get("/api/v1/companies/{company_id}/user-data-only")
    async def user_data_only(company_id: int) -> dict[str, object]:
        return {
            "company_id": company_id,
            "company_name": "Selskapet har ingen ansatte i Bergen AS",
            "description": "Bilaget finnes ikke i regnskapet fra 2024.",
            "findings": [
                {
                    "severity": "merknad",
                    "code": "clean_en",
                    "message": "Everything is translated cleanly into English.",
                }
            ],
        }

    root_myntos = logging.getLogger("myntos")
    had_handler = recorder.RECORDER in root_myntos.handlers
    if not had_handler:
        root_myntos.addHandler(recorder.RECORDER)
    recorder.RECORDER.take()

    try:
        transport = ASGITransport(app=probe_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Norwegian request -> zero audit logs.
            res_nb = await client.get(
                "/api/v1/companies/42/unlocalized-demo",
                headers={"X-Myntos-Language": "nb"},
            )
            assert res_nb.status_code == 200
            assert recorder.RECORDER.take() == []

            # 2. English request with unlocalized finding -> logged once, zero PII!
            res_en = await client.get(
                "/api/v1/companies/42/unlocalized-demo",
                headers={"X-Myntos-Language": "en"},
            )
            assert res_en.status_code == 200
            seen = recorder.RECORDER.take()
            assert len(seen) == 1
            occ = seen[0]
            assert occ.logger == "myntos.core.i18n"
            assert occ.route == "GET /api/v1/companies/{company_id}/unlocalized-demo"
            assert "(findings)" in occ.template
            assert "Hemmelig" not in occ.template
            assert "9876" not in occ.template
            assert "42" not in (occ.route or "")

            # 3. English request where localize_text() already logged the miss -> deduplicated!
            res_dedup = await client.get(
                "/api/v1/companies/42/localized-miss-demo",
                headers={"X-Myntos-Language": "en"},
            )
            assert res_dedup.status_code == 200
            seen_dedup = recorder.RECORDER.take()
            assert len(seen_dedup) == 1
            assert seen_dedup[0].count == 1
            assert "(localize_text)" in seen_dedup[0].template
            assert "Hemmelig" not in seen_dedup[0].template

            # 4. English request with Norwegian user-entered fields only -> zero logs!
            res_user = await client.get(
                "/api/v1/companies/42/user-data-only",
                headers={"X-Myntos-Language": "en"},
            )
            assert res_user.status_code == 200
            assert recorder.RECORDER.take() == []
    finally:
        recorder.RECORDER.take()
        if not had_handler:
            root_myntos.removeHandler(recorder.RECORDER)


def test_client_errors_accepts_untranslated_en_ui_kind(
    client: TestClient,
) -> None:
    """POST /api/v1/klientfeil accepts zero-PII untranslated_en_ui reports."""
    from myntos.api.v1 import client_errors
    from myntos.core.config import get_settings

    client_errors.reset_rate_limit()
    recorder.RECORDER.take()
    origin = next(o for o in get_settings().all_cors_origins if o != "*")

    res = client.post(
        "/api/v1/klientfeil",
        headers={"Origin": origin},
        json={
            "app": "web",
            "kind": "untranslated_en_ui",
            "exception": "I18nLeakError",
            "page": "/aksjonaer/",
            "frames": [
                {
                    "file": "frontend/src/lib/i18n.ts",
                    "line": 0,
                    "function": "i18n.findings",
                }
            ],
        },
    )
    assert res.status_code == 204
    recorded = recorder.RECORDER.take()
    assert len(recorded) == 1
    assert recorded[0].template == "Untranslated or mixed Norwegian text in English UI"
    assert recorded[0].exception == "I18nLeakError"
    assert recorded[0].route == "/aksjonaer/"
    assert recorded[0].frames == [
        {
            "file": "frontend/src/lib/i18n.ts",
            "line": 0,
            "function": "i18n.findings",
            "code": None,
        }
    ]


def test_all_error_message_en_pattern_templates_are_valid() -> None:
    """Every regex replacement template in ``_PATTERNS_EN`` must parse cleanly in ``re.sub``."""
    failures: list[str] = []
    for idx, (pattern, replacement) in enumerate(em._PATTERNS_EN):
        dummy = re.compile("()" * pattern.groups)
        try:
            dummy.sub(replacement, "")
        except re.error as err:
            failures.append(f"_PATTERNS_EN[{idx}] ({pattern.pattern!r}): {err}")
    assert failures == [], "Invalid replacement templates in error_messages_en:\n" + "\n".join(
        failures
    )


@pytest.mark.parametrize(
    "norwegian_sample",
    [
        "Kontoen har allerede 5 bevegelser i perioden 01.03.2026\u201331.03.2026. "
        "2 linje(r) med samme dato, retning og beløp hoppes over for å unngå duplikater.",
        "Kontoen har allerede 5 bevegelser fra tidligere import eller en tilkoblet bank i perioden "
        "01.03.2026\u201331.03.2026. Kontroller at du ikke importerer duplikater.",
        "openai-apps-challenge er ikke konfigurert",
        "Leverandøren rapporterte 25 % mva, men selskapet er ikke mva-registrert på "
        "oppgjørsdatoen. Kontroller mva-oppsettet i nettbutikken/kassen og bekreft "
        "mva-kode før bokføring.",
        "Ukjent mva-sats (19 %) fra leverandøren. Velg norsk mva-kode manuelt før bokføring.",
        "Leverandøren foreslo mva-kode 3, men selskapet er ikke mva-registrert på "
        "oppgjørsdatoen. Bekreft riktig mva-kode før bokføring.",
        "Standard mva-kode (3) på tilkoblingen stemmer ikke med at selskapet ikke er "
        "mva-registrert på oppgjørsdatoen.",
        "Oppgjøret er i EUR, ikke NOK. Valutaoppgjør må kontrolleres og bokføres manuelt "
        "med riktig valutakurs før bokføring.",
        "Salgslinje 2 mangler bekreftet mva-kode.",
        "Bilaget går ikke opp (debet 1000.00 kr mot kredit 990.00 kr, differanse 10.00 kr). "
        "Kontroller oppgjøret hos stripe.",
        "Beregnet netto (1000.00 NOK) avviker fra utbetalingen (995.00 NOK).",
        "Beregnet netto (1000.00 NOK) avviker fra Klarnas utbetalingsbeløp (995.00 NOK).",
        "Beregnet netto (1000.00 NOK) avviker fra rapportert Stripe-utbetaling (995.00 NOK).",
        "Selskapet er oppløst med siste dag 30.06.2026; bokføring etter denne datoen blir avvist.",
        "Regnskapsåret 2025 er avsluttet og tar ikke imot nye bilag før det eventuelt "
        "gjenåpnes under Årsavslutning.",
        "Selskapets første regnskapsår i Myntos er 2026; det går ikke an å bokføre på 2025.",
        "Måneden 2026-03 er låst under Periodelås. Lås den opp før du bokfører.",
    ],
)
def test_newly_added_warnings_translate_cleanly_to_english(norwegian_sample: str) -> None:
    translated = em.localize_text(norwegian_sample, language="en")
    assert translated != norwegian_sample
    assert not looks_like_untranslated_norwegian(translated), translated


def test_error_wrapper_parsers_handle_all_affixes_in_linear_time() -> None:
    """Wrapper extraction handles all job/filename prefixes and resists whitespace ReDoS."""
    import time

    assert (
        em.localize_text("«fil.csv»: fant ingen gyldige bilagslinjer i filen.", language="en")
        == "'fil.csv': No valid voucher lines were found in the file."
    )
    assert em.localize_text(
        "Ingenting ble lagt i bilagsarkivet: "
        "Filene ble slettet etter 14 dager. Last dem opp på nytt.",
        language="en",
    ).startswith("Nothing was added to the voucher archive: ")
    assert em.localize_text(
        "Ikke alle dokumentene i eksporten ble tatt vare på. "
        "Lageret for dokumenter svarte ikke. Prøv igjen om litt. "
        "Det som er tatt vare på, blir ikke lagt inn to ganger",
        language="en",
    ).startswith("Not all documents in the export were saved. ")

    # Malformed filename wrappers must not match across nested guillemets or without space.
    assert em._split_filename_wrapper("«a»b»: hello") is None
    assert em._split_filename_wrapper("«»: hello") is None
    assert em._split_filename_wrapper("«a»:hello") is None

    # Pathological repeated spaces followed by a newline must complete in linear time.
    spaces = "  " * 20_000
    t0 = time.monotonic()
    assert em._split_filename_wrapper(f"«fil.csv»: {spaces}\nx") is None
    assert em._unwrap_affix(f"Ingenting ble ført: {spaces}\nx", em._NOTHING_POSTED_PREFIX) is None
    assert (
        em._unwrap_affix(
            f"{em._DOCS_STOPPED_POSTED_PREFIX} {spaces}\nx",
            em._DOCS_STOPPED_POSTED_PREFIX,
            em._DOCS_STOPPED_SUFFIX,
        )
        is None
    )
    assert em.localize_text(f"Ugyldig organisasjonsnummer: {spaces}\nx", language="en").startswith(
        "Ugyldig organisasjonsnummer:"
    )
    assert time.monotonic() - t0 < 0.5


@pytest.mark.parametrize(
    "norwegian_sample",
    [
        "Automatisk bankkobling (PSD2) er ikke tilgjengelig i et testforetak. "
        "Du kan fortsatt importere kontoutskrift manuelt (CSV eller camt.053) "
        "for å teste bankavstemming.",
        "Automatisk bankkobling (PSD2) er ikke tilgjengelig i et testforetak. "
        "Du kan fortsatt importere kontoutskrifter (CSV eller camt.053) manuelt "
        "for å teste bankavstemming.",
        "Automatisk bankkobling (PSD2) krever en betalt plan i produksjon. "
        "På gratisplanen kan du fortsatt importere camt.053-kontoutskrifter, "
        "OCR/camt.054 og eksportere pain.001-betalingsfiler gratis.",
        "PSD2-samtykket utløper snart. "
        "Forny samtykket snart for å unngå opphold i banktransaksjonene.",
        "Altinn Dialogporten er ikke tilgjengelig i et testforetak.",
        "Oppslag mot Merverdiavgiftsregisteret er ikke tilgjengelig i et testforetak.",
        "Oppslag mot Skatteetatens innsendingsstatus er ikke tilgjengelig i et testforetak.",
        "Bekreft e-postadressen din først (lenken i e-posten) før du bruker KI i et testforetak.",
    ],
)
def test_open_banking_and_test_company_messages_translate_without_audit_leaks(
    norwegian_sample: str,
) -> None:
    """Open Banking and test-company messages must translate cleanly with zero audit ERRORs."""
    root_myntos = logging.getLogger("myntos")
    had_handler = recorder.RECORDER in root_myntos.handlers
    if not had_handler:
        root_myntos.addHandler(recorder.RECORDER)
    recorder.RECORDER.take()
    try:
        translated = em.localize_text(norwegian_sample, language="en")
        assert translated != norwegian_sample
        assert not looks_like_untranslated_norwegian(translated), translated
        assert recorder.RECORDER.take() == []
    finally:
        recorder.RECORDER.take()
        if not had_handler:
            root_myntos.removeHandler(recorder.RECORDER)


def test_open_banking_status_in_english_on_test_company_emits_zero_i18n_audit_errors(
    client: TestClient,
) -> None:
    """Regression for myntos#101: GET /betalinger/bankkobling on an English test company."""
    from datetime import date
    from decimal import Decimal

    from myntos.api.v1.bank_payments_helpers import _localize_open_banking_message
    from myntos.api.v1.open_banking_ztl.helpers import instruction_response
    from myntos.core.clock import utc_now
    from myntos.core.i18n import _current_lang
    from myntos.domain.bank.payment_models import BankPaymentInstruction
    from tests.conftest import register, write

    session = register(client, "en-psd2-test@example.com")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "is_test": True, "vat_registered": True},
    )
    assert created.status_code == 201, created.text
    company_id = created.json()["id"]

    root_myntos = logging.getLogger("myntos")
    had_handler = recorder.RECORDER in root_myntos.handlers
    if not had_handler:
        root_myntos.addHandler(recorder.RECORDER)
    recorder.RECORDER.take()

    try:
        resp = client.get(
            f"/api/v1/companies/{company_id}/betalinger/bankkobling",
            headers={"X-Myntos-Language": "en"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["plan_allowed"] is False
        assert body["plan_message"] is not None
        assert "test company" in body["plan_message"].lower()
        assert not looks_like_untranslated_norwegian(body["plan_message"])
        for provider in body["providers"]:
            assert not looks_like_untranslated_norwegian(provider["status_message"])
        assert recorder.RECORDER.take() == []

        # Payment remittance ``message`` is customer/bank data, not system prose:
        # serializing a Norwegian remittance message in English mode must keep it
        # verbatim and never trigger an ``i18n_audit`` ERROR.
        now_ts = utc_now()
        remittance = "Betaling for faktura som ikke har KID fra leverandøren"
        row = BankPaymentInstruction(
            id=1,
            company_id=company_id,
            provider="ztl",
            kind="domestic",
            end_to_end_id="e2e-remittance-check",
            source_account="12345678903",
            source_currency="NOK",
            creditor_name="Leverandør AS",
            creditor_account="12345678903",
            creditor_country="NO",
            amount=Decimal("250.00"),
            currency="NOK",
            due_date=date(2026, 12, 28),
            remittance_type="message",
            message=remittance,
            is_forward=False,
            fx_terms_accepted=False,
            insufficient_balance_warned=False,
            status="Unsigned",
            created_at=now_ts,
            updated_at=now_ts,
        )
        tok = _current_lang.set("en")
        try:
            serialized = instruction_response(row)
            assert serialized.message == remittance
            assert recorder.RECORDER.take() == []

            # Genuinely unknown Norwegian prose passed to ``_localize_open_banking_message``
            # must still surface in ``RECORDER`` (no silent swallowing).
            unknown = "Denne ukjente bankmeldingen finnes ikke i oversettelsen ennå."
            assert _localize_open_banking_message(unknown) == unknown
            seen = recorder.RECORDER.take()
            assert len(seen) == 1
            assert "(localize_text)" in seen[0].template
        finally:
            _current_lang.reset(tok)
    finally:
        recorder.RECORDER.take()
        if not had_handler:
            root_myntos.removeHandler(recorder.RECORDER)
