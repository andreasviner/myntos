"""Pass-1 audit regression tests for ``be-core-i18n`` (i18n, i18n_audit, error_messages_en)."""

from __future__ import annotations

import ast
import gzip
import json
import logging
import re
import time
from collections import defaultdict
from pathlib import Path

import pytest
from fastapi import FastAPI, Response
from httpx import ASGITransport, AsyncClient
from starlette.datastructures import Headers

from myntos.core import (
    _error_messages_analyse_en as m_analyse,
)
from myntos.core import (
    _error_messages_domain_en as m_domain,
)
from myntos.core import (
    _error_messages_review_en as m_review,
)
from myntos.core import (
    _error_messages_skatt_en as m_skatt,
)
from myntos.core import (
    _error_messages_toll_en as m_toll,
)
from myntos.core import (
    _error_messages_wave16_en as m_w16,
)
from myntos.core import (
    _error_messages_waves_en as m_waves,
)
from myntos.core import (
    error_messages_en as em,
)
from myntos.core import i18n, i18n_audit
from myntos.core.findings_en import (
    aarsregnskap as f_aar,
)
from myntos.core.findings_en import (
    accounting_checks as f_acc,
)
from myntos.core.findings_en import (
    arsoppgjor as f_ars,
)
from myntos.core.findings_en import (
    saft_errors as f_se,
)
from myntos.core.findings_en import (
    saft_export as f_sx,
)
from myntos.core.findings_en import (
    saft_import as f_si,
)
from myntos.core.findings_en import (
    skattemelding as f_sk,
)
from myntos.domain.server_errors import recorder

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "myntos"


# --- i18n.py: tag validation, Accept-Language hardening, header lookup, contextvars ---


def test_parse_language_tag_rejects_malformed_and_oversized_inputs() -> None:
    assert i18n.parse_language_tag("en") == "en"
    assert i18n.parse_language_tag("en-GB") == "en"
    assert i18n.parse_language_tag("en_US") == "en"
    assert i18n.parse_language_tag("nb-NO") == "nb"
    assert i18n.parse_language_tag("nn") == "nb"
    assert i18n.parse_language_tag("no") == "nb"

    assert i18n.parse_language_tag("en-US, nb") is None
    assert i18n.parse_language_tag("en-") is None
    assert i18n.parse_language_tag("en;q=0") is None
    assert i18n.parse_language_tag("en-" + "a" * 100) is None
    assert i18n.parse_language_tag("   ") is None


def test_parse_accept_language_rejects_non_rfc_qvalues_and_bounds_hostile_headers() -> None:
    assert i18n.parse_accept_language("en;q=+0.5, nb;q=0.4") == "nb"
    assert i18n.parse_accept_language("en;q=1e-1, nb;q=0.05") == "nb"
    assert i18n.parse_accept_language("en;q=0.5_0, nb;q=0.4") == "nb"
    assert i18n.parse_accept_language("en;q=0." + "9" * 20 + ", nb;q=0.5") == "nb"
    assert i18n.parse_accept_language("en;q=0." + "9" * 5000) is None
    assert i18n.parse_accept_language("en;q=0., nb;q=0.5") == "nb"
    assert i18n.parse_accept_language("en;q=1., nb;q=0.5") == "en"

    t0 = time.monotonic()
    assert i18n.parse_accept_language("en," * 50_000) == "en"
    assert i18n.parse_accept_language("en;" * 50_000) == "en"
    assert i18n.parse_accept_language("a" * 200_000) is None
    assert time.monotonic() - t0 < 0.2


def test_resolve_request_language_from_headers_is_case_insensitive_for_plain_dicts() -> None:
    assert i18n.resolve_request_language_from_headers({"accept-language": "en-US,en;q=0.9"}) == (
        "en",
        True,
    )
    assert i18n.resolve_request_language_from_headers({"x-myntos-language": "en"}) == ("en", True)
    assert i18n.resolve_request_language_from_headers(
        {"X-MYNTOS-LANGUAGE": "nb", "accept-language": "en"}
    ) == ("nb", True)
    assert i18n.resolve_request_language_from_headers(Headers({"accept-language": "en"})) == (
        "en",
        True,
    )


@pytest.mark.asyncio
async def test_request_language_middleware_resets_contextvars_on_exception() -> None:
    async def failing_app(scope, receive, send) -> None:  # type: ignore[no-untyped-def]
        del scope, receive, send
        assert i18n.current_language() == "nb"
        i18n.set_language_from_user("en")
        assert i18n.current_language() == "en"
        raise RuntimeError("boom")

    mw = i18n.RequestLanguageMiddleware(failing_app)
    scope = {"type": "http", "headers": []}
    with pytest.raises(RuntimeError, match="boom"):
        await mw(scope, None, None)  # type: ignore[arg-type]

    assert i18n.current_language() == "nb"
    assert i18n._explicit_header.get() is False


# --- i18n_audit.py: quote/apostrophe accuracy, speed, media types, compression ---


def test_i18n_audit_ignores_quoted_norwegian_names_but_catches_apostrophe_sandwiched_nb() -> None:
    assert not i18n_audit.looks_like_untranslated_norwegian(
        "Company 'Selskapet har ingen ansatte i Bergen AS' was not found."
    )
    assert not i18n_audit.looks_like_untranslated_norwegian(
        'Project "Kan ikke endres AS" is deactivated.'
    )
    assert not i18n_audit.looks_like_untranslated_norwegian(
        "The company lacks access to “Krav og betalinger hos Skatteetaten”."
    )
    # Two English possessives/contractions must never swallow Norwegian prose between them.
    assert i18n_audit.looks_like_untranslated_norwegian(
        "The company's account har ingen saldo, and the user's file is missing."
    )
    assert i18n_audit.looks_like_untranslated_norwegian(
        "It isn't ready because regnskapsåret 2026 er ikke avsluttet and we can't proceed."
    )


def test_i18n_audit_scans_500kb_adversarial_input_quickly() -> None:
    t0 = time.monotonic()
    assert not i18n_audit.looks_like_untranslated_norwegian("a-" * 250_000)
    assert time.monotonic() - t0 < 0.35


@pytest.mark.asyncio
async def test_english_response_audit_middleware_media_types_and_gzip() -> None:
    probe_app = FastAPI()
    probe_app.add_middleware(i18n_audit.EnglishResponseAuditMiddleware)
    probe_app.add_middleware(i18n.RequestLanguageMiddleware)

    @probe_app.get("/api/v1/problem-json")
    async def problem_json() -> Response:
        payload = json.dumps({"detail": "Konto 1920 finnes ikke i kontoplanen."}).encode("utf-8")
        return Response(content=payload, media_type="application/problem+json")

    @probe_app.get("/api/v1/gzip-json")
    async def gzip_json() -> Response:
        payload = gzip.compress(
            json.dumps({"detail": "Konto 1920 finnes ikke i kontoplanen."}).encode("utf-8")
        )
        return Response(
            content=payload,
            media_type="application/json",
            headers={"Content-Encoding": "gzip"},
        )

    @probe_app.get("/api/v1/non-json-prefix")
    async def non_json_prefix() -> Response:
        return Response(
            content=b'{"detail": "Konto 1920 finnes ikke i kontoplanen."}',
            media_type="application/json-custom",
        )

    root_myntos = logging.getLogger("myntos")
    had_handler = recorder.RECORDER in root_myntos.handlers
    if not had_handler:
        root_myntos.addHandler(recorder.RECORDER)
    recorder.RECORDER.take()
    try:
        async with AsyncClient(transport=ASGITransport(app=probe_app), base_url="http://test") as c:
            r1 = await c.get("/api/v1/problem-json", headers={"X-Myntos-Language": "en"})
            assert r1.status_code == 200
            assert len(recorder.RECORDER.take()) == 1

            r2 = await c.get("/api/v1/gzip-json", headers={"X-Myntos-Language": "en"})
            assert r2.status_code == 200
            assert recorder.RECORDER.take() == []

            r3 = await c.get("/api/v1/non-json-prefix", headers={"X-Myntos-Language": "en"})
            assert r3.status_code == 200
            assert recorder.RECORDER.take() == []
    finally:
        recorder.RECORDER.take()
        if not had_handler:
            root_myntos.removeHandler(recorder.RECORDER)


# --- error_messages_en + submodules: passkeys, mixed NB leaks, duplicates, ReDoS ---


def test_all_passkeys_error_strings_translate_cleanly_to_english() -> None:
    """Every Norwegian error string raised in ``auth/passkeys.py`` has a clean EN translation."""
    # Explicit check for the cross-part handoff from be-auth-sessions.
    assert (
        em.translate_error_detail(
            "invalid_passkey_payload", "duplisert nøkkel i CBOR-kart", language="en"
        )
        == "Duplicate key in CBOR map."
    )

    tree = ast.parse((_SRC_ROOT / "auth" / "passkeys.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call)):
            continue
        for arg in node.exc.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                sample = arg.value
            elif isinstance(arg, ast.JoinedStr):
                raw = "".join(str(v.value) for v in arg.values if isinstance(v, ast.Constant))
                fill = "webauthn.create" if "WebAuthn-type" in raw else "10"
                sample = "".join(
                    str(v.value) if isinstance(v, ast.Constant) else fill for v in arg.values
                )
            else:
                continue
            translated = em._translate_known_en(sample.strip())
            assert translated is not None, f"Missing passkey EN translation: {sample!r}"
            assert not i18n_audit.looks_like_untranslated_norwegian(translated), translated


@pytest.mark.parametrize(
    ("nb", "expected"),
    [
        # pain001_guards / pain001
        (
            "leverandørfaktura F-10 ligger allerede i betalingsbunt B-1 (status: draft)",
            "Supplier invoice F-10 is already included in payment batch B-1 (status: draft).",
        ),
        (
            "lønnsutbetalingen for denne lønnskjøringen ligger allerede i betalingsbunt B-1 "
            "(status: draft)",
            "Salary payout for this payroll run is already included in payment batch B-1 "
            "(status: draft).",
        ),
        (
            "forskuddstrekk for denne lønnskjøringen har allerede en aktiv eller fullført "
            "PSD2-betaling (status: pending)",
            "Tax withholding for this payroll run already has an active or completed PSD2 "
            "payment (status: pending).",
        ),
        # ztl_service/booking.py
        (
            "Forskuddstrekk for denne lønnskjøringen er allerede bokført. "
            "Kontroller Bankavstemming eller lønnsoversikten før du bokfører på nytt.",
            "Tax withholding for this payroll run has already been booked. Check Bank "
            "Reconciliation or the payroll overview before booking again.",
        ),
        (
            "Lønnsutbetaling på 35000.00 kr overstiger gjenstående ubetalt beløp (10000.00 kr) "
            "på denne lønnskjøringen. Kontroller Bankavstemming før du bokfører på nytt.",
            "Salary payout of 35000.00 NOK exceeds the remaining unpaid amount (10000.00 NOK) "
            "on this payroll run. Check Bank Reconciliation before booking again.",
        ),
        # avtaler/service.py Norwegian months
        (
            "Husleie for mars 2026 er allerede fakturert for de valgte leieforholdene",
            "Rent for March 2026 has already been invoiced for the selected leases.",
        ),
        (
            "Ingen valgte leieforhold løper i mai 2026 "
            "(leieforholdene har ikke startet ennå eller har utløpt)",
            "None of the selected leases are active in May 2026 "
            "(leases have not started yet or have expired).",
        ),
        (
            "Ingen valgte leieforhold har startet i oktober 2026 (startdato er ikke nådd)",
            "None of the selected leases have started in October 2026 (start date not reached).",
        ),
        (
            "Ingen valgte leieforhold løper i desember 2026 (sluttdato er passert)",
            "None of the selected leases are active in December 2026 (end date has passed).",
        ),
        # Size-limit exact errors no longer shadowed by generic ^(.+?) er for stort$
        ("bildet er for stort", "The image is too large."),
        (
            "svaret fra ekstern server er for stort",
            "The response from the external server is too large.",
        ),
        (
            "svaret fra mottakerens SMP er for stort",
            "The response from the recipient's SMP is too large.",
        ),
        ("beløpet er for stort", "The amount is too large."),
        # Line prefixes in wave16 and arsoppgjor decimal_problem
        (
            "Inngående linje 2: konto 1920 er deaktivert i kontoplanen.",
            "Opening line 2: account 1920 is deactivated in the chart of accounts.",
        ),
        (
            "Utgående linje 4: verdien er for stor.",
            "Closing line 4: the value is too large.",
        ),
        (
            "Linje 3: antallet er for stort.",
            "Line 3: quantity is too large.",
        ),
        (
            "Opening line 2: enhetsverdien må være et gyldig tall.",
            "Opening line 2: enhetsverdien må være et gyldig tall.",
        ),
        (
            "Inngående linje 2: enhetsverdien må være et gyldig tall.",
            "Opening line 2: unit value must be a valid number.",
        ),
        # aksjonaer/_bounds.py Norwegian labels
        (
            "inngående antall aksjer overstiger tillatt tallgrense",
            "Opening number of shares exceeds the allowed numeric limit.",
        ),
        (
            "inngående pålydende overstiger tillatt grense (må være under 1 000 000 000 000)",
            "Opening par value exceeds the allowed limit (must be under 1,000,000,000,000).",
        ),
        # arsoppgjor.py \2 group fix
        (
            "Inngående balanse er tellingen for 2024, uendret (takseringsreglene § 5-2 siste "
            "ledd). Send ingen inngående linjer; er den feil, rett tellingen for 2025.",
            "The opening balance is carried forward unchanged from the 2024 count (Norwegian "
            "tax valuation rules Section 5-2). Do not send opening lines; if it is wrong, "
            "correct the 2025 count instead.",
        ),
    ],
)
def test_previously_leaking_messages_translate_without_norwegian(nb: str, expected: str) -> None:
    if nb.startswith("Opening line"):
        # Sanity check: already-English line prefix with unknown Norwegian body stays untouched.
        assert em._translate_known_en(nb) is None
        return
    out = em.localize_text(nb, language="en")
    assert out == expected
    assert not i18n_audit.looks_like_untranslated_norwegian(out)


def test_account_wrapper_translates_known_tail_and_reports_unknown_norwegian_tail() -> None:
    assert (
        em.localize_text("konto 1920: beløpet er for stort", language="en")
        == "Account 1920: The amount is too large."
    )
    assert (
        em.localize_text("«fil.csv»: beløpet er for stort", language="en")
        == "'fil.csv': The amount is too large."
    )
    assert (
        em.localize_text("jordbruk_inngaaende_saldo er for stort", language="en")
        == "jordbruk_inngaaende_saldo is too large."
    )
    root_myntos = logging.getLogger("myntos")
    had_handler = recorder.RECORDER in root_myntos.handlers
    if not had_handler:
        root_myntos.addHandler(recorder.RECORDER)
    recorder.RECORDER.take()
    try:
        unknown = "konto 1920: denne helt ukjente feilen finnes ikke i oversettelsen ennå."
        assert em.localize_text(unknown, language="en") == unknown
        seen = recorder.RECORDER.take()
        assert len(seen) == 1
        assert "(localize_text)" in seen[0].template
    finally:
        recorder.RECORDER.take()
        if not had_handler:
            root_myntos.removeHandler(recorder.RECORDER)


def test_no_cross_module_duplicate_exact_translation_keys() -> None:
    tree_em = ast.parse((_SRC_ROOT / "core" / "error_messages_en.py").read_text(encoding="utf-8"))
    inline_exact: dict[str, str] = {}
    for stmt in tree_em.body:
        if (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.target.id == "_EXACT_EN"
            and isinstance(stmt.value, ast.Dict)
        ):
            for k, v in zip(stmt.value.keys, stmt.value.values, strict=True):
                if (
                    isinstance(k, ast.Constant)
                    and isinstance(k.value, str)
                    and isinstance(v, ast.Constant)
                    and isinstance(v.value, str)
                ):
                    inline_exact[k.value] = v.value

    sources = [
        ("inline", inline_exact),
        ("aarsregnskap", f_aar.EXACT_EN),
        ("arsoppgjor", f_ars.EXACT_EN),
        ("skattemelding", f_sk.EXACT_EN),
        ("accounting_checks", f_acc.EXACT_EN),
        ("saft_export", f_sx.EXACT_EN),
        ("saft_import", f_si.EXACT_EN),
        ("saft_errors", f_se.EXACT_EN),
        ("analyse", m_analyse.ANALYSE_EXACT_EN),
        ("domain", m_domain.DOMAIN_EXTRA_EXACT_EN),
        ("review", m_review.REVIEW_EXTRA_EXACT_EN),
        ("skatt", m_skatt.SKATT_EXACT_EN),
        ("toll", m_toll.TOLL_EXACT_EN),
        ("wave16", m_w16.WAVE16_EXTRA_EXACT_EN),
        (
            "waves_own",
            {
                k: v
                for k, v in m_waves.WAVES_EXTRA_EXACT_EN.items()
                if k not in m_w16.WAVE16_EXTRA_EXACT_EN
            },
        ),
    ]
    by_folded: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for src_name, mapping in sources:
        for key in mapping:
            by_folded[key.strip().rstrip(".").casefold()].append((src_name, key))

    duplicates = {fk: hits for fk, hits in by_folded.items() if len(hits) > 1}
    assert duplicates == {}, f"Duplicate/shadowed exact translation keys: {duplicates}"


def test_patterns_and_colon_tail_resist_redos_and_amplification() -> None:
    adversarial_inputs = [
        (
            "Avvik i oppgjørsfilen: beregnet netto (salg "
            + "1 - refusjoner " * 60
            + "1 - gebyrer 1 = 1 kr)!"
        ),
        "leverandørkreditnota " + "x tilhører " * 60 + "FAIL!",
        "Bilaget går ikke opp (debet " + "1 kr mot kredit " * 60 + "FAIL!",
        (
            "Du må godta prisene for bankbetalinger før du kan sende eller godkjenne "
            "utgående betalinger via PSD2: " + "1 kr per innenlands " * 60 + "FAIL!"
        ),
        "Myntos har allerede 5 bilag fra " + "01.01.2026 til " * 60 + "FAIL!",
        "Debet " + "100 og kredit " * 60 + "FAIL!",
        "Oppgjøret " + "a fra " * 60 + "FAIL!",
        "ugyldig beløp for x: " + "foo: " * 80 + "bar.",
    ]
    t0 = time.monotonic()
    for inp in adversarial_inputs:
        em._translate_known_en(inp)
    elapsed = time.monotonic() - t0
    assert elapsed < 0.25, f"Pattern/colon-tail ReDoS regression: took {elapsed:.3f}s"

    # Every pattern must be anchored and work with fullmatch + expand.
    for idx, (pat, repl) in enumerate(em._PATTERNS_EN):
        assert pat.pattern.startswith("^") and pat.pattern.endswith("$"), (
            f"Unanchored pattern [{idx}]: {pat.pattern!r}"
        )
        dummy = re.compile("()" * pat.groups).fullmatch("")
        assert dummy is not None
        dummy.expand(repl)
