"""Skatteetaten Krav og betalinger: the client, the route and what an incomplete answer says.

The answers are the examples from Skatteetaten's own documentation (version
1.5.0), cut down, or invented. No real network request is ever made.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.api.v1 import meldinger as meldinger_api
from myntos.core.config import Settings
from myntos.core.error_messages_en import localize_text
from myntos.core.i18n import _current_lang
from myntos.core.i18n_audit import looks_like_untranslated_norwegian
from myntos.domain.avstemming.service import payroll_tax
from myntos.domain.avstemming.skatt_booking import TaxBalancesSnapshot
from myntos.domain.ledger.models import Company
from myntos.domain.skatt import krav as krav_domain
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import krav as ske_krav
from myntos.integrations.skatteetaten.krav import KravItem, KravOgBetalingerSnapshot, Mangel
from tests._skatteetaten_stub import (
    ORGNR,
    SIBLING_ORGNR,
    answer_by_endpoint,
    configure_env,
    create_company,
    refusal,
)
from tests.conftest import agent_header, insert_system_user, join_company

TODAY = date(2026, 11, 6)
PERSON = "04827896468"  # The invented person in Skatteetaten's own example.
PROD = Settings(skatteetaten_api_base_url="https://api.skatteetaten.no")
TEST = Settings(skatteetaten_api_base_url="https://api-test.sits.no")
FROM = date(2026, 1, 1)


@pytest.fixture(autouse=True)
def fixed_dates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(meldinger_api, "_today", lambda: TODAY)


def _text(*pairs: tuple[str, str]) -> dict[str, Any]:
    return {"spraakTekst": [{"spraak": language, "tekst": text} for language, text in pairs]}


def _forfall(due: str, left: float, *, kid: str | None = None, **extra: Any) -> dict[str, Any]:
    info: dict[str, Any] = {"konto": {"kontonummer": "63450624804", "kontoeiersNavn": "NAVN"}}
    if kid is not None:
        info["kidnummer"] = kid
    return {
        "kravforfallsIdentifikator": "93d29b06",
        "forfallsdato": due,
        "opprinneligBeloep": left,
        "gjenstaaendeBeloep": left,
        "betalingsinformasjon": info,
        **extra,
    }


def _krav(**changes: Any) -> dict[str, Any]:
    """Skatteetaten's example claim, for the company the tests use."""
    claim: dict[str, Any] = {
        "partIdentifikator": ORGNR,
        "kravidentifikator": "krav-1234",
        "kravtype": "RESTSKATT",
        "opprinneligBeloep": 10000.0,
        "gjenstaaendeBeloep": 10000.0,
        "kravforfall": [_forfall("2023-02-21", 10000.0)],
        "stipulerteRenter": 200.0,
        "kravbeskrivelse": _text(("nb", "Restskatt"), ("en", "Residual tax")),
        "kravperiode": {"periodeBeskrivelse": _text(("nb", "2023/02"))},
        "kravgruppe": "Skatt",
        "fastsettingsmaate": "blank",
    }
    claim.update(changes)
    return claim


def _aapne(*claims: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {
        "partIdentifikator": ORGNR,
        "skjermet": False,
        "aapentKravMedGjenstaaendeBeloep": list(claims),
        **changes,
    }


def _decimals(payload: Any) -> Any:
    """The payload as the client reads it: through JSON, with no float left."""
    return json.loads(json.dumps(payload), parse_float=Decimal)


def _read(payload: Any) -> ske_krav.KravSvar:
    return ske_krav.parse_aapne_krav(_decimals(payload), orgnr=ORGNR)


def _ok(payload: Any) -> httpx.Response:
    return httpx.Response(200, content=json.dumps(payload).encode())


INNBETALINGER: dict[str, Any] = {
    "partIdentifikator": ORGNR,
    "periode": {"fraOgMed": "2026-01-01", "tilOgMed": "2026-11-06"},
    "skjermet": False,
    "innbetaling": [
        {
            "partIdentifikator": ORGNR,
            "innbetalingsidentifikator": "inn-1234",
            "innbetalingsdato": "2026-03-01",
            "innbetaltBeloep": 1000.10,
            "uplassertBeloep": 0.0,
            "mottakersKontonummer": {"kontonummer": "63450624804"},
            "innbetaltFra": {
                "kidnummer": "123456789-",
                "konto": {"kontoeiersNavn": "LYSTIG KLAM KATT TUSJ", "kontonummer": "******43210"},
            },
            "plassertKrav": [
                {
                    "kravforfallIdentifikator": "93d29b06",
                    "plassertBeloep": 1000.10,
                    "kravbeskrivelse": _text(("nb", "Restskatt")),
                }
            ],
            "innbetalingstype": "bankoverføring",
        }
    ],
}
UTBETALINGER: dict[str, Any] = {
    "partIdentifikator": ORGNR,
    "periode": {"fraOgMed": "2026-01-01", "tilOgMed": "2026-11-06"},
    "skjermet": False,
    "utbetaling": [
        {
            "partIdentifikator": ORGNR,
            "utbetalingsidentifikator": "147654",
            "utbetaltdato": "2026-08-21",
            "utbetaltBeloep": 62374.0,
            "betaltTil": {"konto": {"kontonummer": "627xxxxxx"}},
            "grunnlagForUtbetaling": {
                "kreditKrav": [
                    {
                        "kravidentifikator": "K-9",
                        "kravtype": "RESTERENDE_SKT_TILB",
                        "opprinneligBeloep": -62374.0,
                        "kravbeskrivelse": _text(("nb", "Tilgode skatt")),
                        "kravperiode": {
                            "periodeBeskrivelse": _text(("nb", "Inntektsår")),
                            "aar": "2025",
                        },
                    }
                ]
            },
            "utbetalingstatus": "underUtbetaling",
        }
    ],
}


async def _snapshot() -> KravOgBetalingerSnapshot:
    return await ske_krav.fetch_krav_og_betalinger(
        "tok", orgnr=ORGNR, from_date=FROM, to_date=TODAY, settings=PROD
    )


# --- Addresses ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        (PROD, "https://kravogbetalinger.api.skatteetaten.no/v1"),
        (TEST, "https://kravogbetalinger.api.skatteetaten-test.no/v1"),
        # The overrides an installation may already have.
        (
            Settings(skatteetaten_krav_api_base_url="https://api.skatteetaten.no"),
            "https://kravogbetalinger.api.skatteetaten.no/v1",
        ),
        (
            Settings(
                skatteetaten_api_base_url="https://api.skatteetaten.no",
                skatteetaten_krav_api_base_url="https://kravogbetalinger.api.skatteetaten-test.no/",
            ),
            "https://kravogbetalinger.api.skatteetaten-test.no/v1",
        ),
        (
            Settings(skatteetaten_krav_api_base_url="https://krav.example.test/base/"),
            "https://krav.example.test/base",
        ),
    ],
)
def test_the_api_has_its_own_host_in_each_environment(settings: Settings, expected: str) -> None:
    assert ske_krav.base_url(settings) == expected


def test_no_host_is_guessed_when_nothing_is_configured() -> None:
    assert ske_krav.is_configured(Settings()) is False
    with pytest.raises(ske_krav.SkatteetatenKravNotConfiguredError):
        ske_krav.base_url(Settings())


async def test_every_endpoint_is_called_with_the_exact_path_and_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alle = {**_aapne(), "krav": [_krav()], "periode": {"fraOgMed": "2026-01-01"}}
    seen = answer_by_endpoint(
        monkeypatch,
        ske_krav,
        {
            "aapnekrav": _ok(_aapne(_krav())),
            "krav": _ok(alle),
            "innbetalinger": _ok(INNBETALINGER),
            "utbetalinger": _ok(UTBETALINGER),
        },
    )
    answer = await ske_krav.fetch_alle_krav(
        "tok-1", orgnr=ORGNR, from_date=FROM, to_date=TODAY, settings=PROD
    )
    assert [item.krav_id for item in answer.krav] == ["krav-1234"]
    await _snapshot()

    root = f"https://kravogbetalinger.api.skatteetaten.no/v1/regnskapssystem/{ORGNR}"
    period = "?fraOgMed=2026-01-01&tilOgMed=2026-11-06"
    assert str(seen[0].url) == f"{root}/krav{period}"
    # The open claims are as of now and take no dates.
    assert str(seen[1].url) == f"{root}/aapnekrav"
    assert {str(request.url) for request in seen[2:]} == {
        f"{root}/innbetalinger{period}",
        f"{root}/utbetalinger{period}",
    }
    assert seen[0].headers["authorization"] == "Bearer tok-1"
    assert all(request.method == "GET" for request in seen)


async def test_more_than_a_year_never_leaves_myntos(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = answer_by_endpoint(monkeypatch, ske_krav, {})
    for fetch in (
        ske_krav.fetch_alle_krav,
        ske_krav.fetch_innbetalinger,
        ske_krav.fetch_utbetalinger,
    ):
        for start, end in (
            (date(2025, 1, 1), TODAY),
            # 366 inclusive days (1 year + 1 day in a non-leap year) triggers 400 KB-006.
            (date(2025, 12, 25), date(2026, 12, 25)),
        ):
            with pytest.raises(ValueError, match="one year"):
                await fetch("tok", orgnr=ORGNR, from_date=start, to_date=end, settings=PROD)
    assert seen == []


async def test_exact_365_inclusive_days_is_accepted_by_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = answer_by_endpoint(
        monkeypatch,
        ske_krav,
        {"innbetalinger": _ok(INNBETALINGER), "utbetalinger": _ok(UTBETALINGER)},
    )
    await ske_krav.fetch_innbetalinger(
        "tok", orgnr=ORGNR, from_date=date(2025, 12, 26), to_date=date(2026, 12, 25), settings=PROD
    )
    await ske_krav.fetch_utbetalinger(
        "tok", orgnr=ORGNR, from_date=date(2026, 1, 1), to_date=date(2026, 12, 31), settings=PROD
    )
    assert str(seen[0].url).endswith("/innbetalinger?fraOgMed=2025-12-26&tilOgMed=2026-12-25")
    assert str(seen[1].url).endswith("/utbetalinger?fraOgMed=2026-01-01&tilOgMed=2026-12-31")


async def test_only_an_organisation_number_is_put_in_the_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = answer_by_endpoint(monkeypatch, ske_krav, {})
    for identifier in (PERSON, "91000000x", "../krav"):
        with pytest.raises(ske_krav.SkatteetatenKravError):
            await ske_krav.fetch_aapne_krav("tok", orgnr=identifier, settings=PROD)
    assert seen == []


# --- Reading claims -----------------------------------------------------------------


def test_the_documented_example_is_read_exactly() -> None:
    answer = _read(_aapne(_krav()))
    assert answer.mangler == ()
    assert answer.krav == (
        KravItem(
            krav_id="krav-1234",
            kravtype="RESTSKATT",
            beskrivelse="Restskatt",
            periode="2023/02",
            opprinnelig_belop=Decimal("10000.00"),
            gjenstaaende_belop=Decimal("10000.00"),
            renter_belop=Decimal("200.00"),
            gebyr_belop=Decimal("0.00"),
            forfallsdato=date(2023, 2, 21),
            kid=None,
            kontonummer="63450624804",
            status="aapen",
        ),
    )


def test_a_claim_with_several_due_dates_has_one_row_for_each() -> None:
    claim = _krav(
        kravtype="FORSKUDDSSKATT",
        opprinneligBeloep=20000,
        gjenstaaendeBeloep=15000,
        kravforfall=[
            _forfall("20260915", 10000, kid="222-"),
            _forfall("2026-03-15", 5000, kid="111", opprinneligBeloep=10000),
        ],
    )
    answer = _read(_aapne(claim))
    rows = [
        (row.forfallsdato, row.gjenstaaende_belop, row.renter_belop, row.kid, row.status)
        for row in answer.krav
    ]
    # The claim's interest is counted once, and a KID keeps its control hyphen.
    assert rows == [
        (date(2026, 3, 15), Decimal("5000.00"), Decimal("200.00"), "111", "delvis_betalt"),
        (date(2026, 9, 15), Decimal("10000.00"), Decimal("0.00"), "222-", "aapen"),
    ]


def test_parts_that_do_not_add_up_become_one_row_with_the_claims_own_amount() -> None:
    claim = _krav(
        gjenstaaendeBeloep=9000.0,
        kravforfall=[
            _forfall("2026-03-15", 5000.0, kid="111"),
            _forfall("2026-09-15", 1000.0, kid="222"),
        ],
    )
    (row,) = _read(_aapne(claim)).krav
    assert row.gjenstaaende_belop == Decimal("9000.00")
    assert row.forfallsdato == date(2026, 3, 15)
    # Neither KID pays the whole claim, so none is suggested. The account is shared.
    assert row.kid is None
    assert row.kontonummer == "63450624804"


def test_credits_and_unplaced_payments_are_money_to_the_company() -> None:
    credit = _krav(kravidentifikator="K-2", gjenstaaendeBeloep=-1200.05, kravforfall=[])
    answer = _read(
        _aapne(
            credit,
            innbetalingMedUplassertBeloep=[
                {"innbetalingsidentifikator": "inn-1", "uplassertBeloep": 0.0},
                {"innbetalingsidentifikator": "inn-2", "uplassertBeloep": 300.0},
            ],
        )
    )
    assert answer.krav == ()
    assert answer.mangler == ()
    assert [(item.tilgode_id, item.belop, item.status) for item in answer.tilgode] == [
        ("K-2", Decimal("1200.05"), None),
        ("inn-2", Decimal("300.00"), "uplassert"),
    ]


@pytest.mark.parametrize(
    ("language", "texts", "expected"),
    [
        ("nb", (("en", "VAT"), ("nn", "Meirverdiavgift"), ("nb", "Merverdiavgift")), "Mer"),
        ("nb", (("en", "VAT"), ("nn", "Meirverdiavgift")), "Meir"),
        ("nb", (("en", "VAT"),), "VAT"),
        ("en", (("nb", "Merverdiavgift"), ("EN", "VAT")), "VAT"),
        ("en", (("nn", "Meirverdiavgift"), ("nb", "Merverdiavgift")), "Mer"),
        # No text at all falls back to the type.
        ("nb", (), "RESTSKATT"),
    ],
)
def test_the_text_follows_the_readers_language(
    language: str, texts: tuple[tuple[str, str], ...], expected: str
) -> None:
    payload = _aapne(_krav(kravbeskrivelse=_text(*texts)))
    token = _current_lang.set(language)  # type: ignore[arg-type]
    try:
        (row,) = _read(payload).krav
    finally:
        _current_lang.reset(token)
    assert row.beskrivelse.startswith(expected)


@pytest.mark.parametrize(
    ("period", "expected"),
    [
        ({"periodeBeskrivelse": _text(("nb", "4. termin")), "aar": "2026"}, "4. termin 2026"),
        ({"periodeBeskrivelse": _text(("nb", "4. termin 2026")), "aar": "2026"}, "4. termin 2026"),
        ({"periodeBeskrivelse": _text(), "aar": "2026"}, "2026"),
        (
            {"periodeBeskrivelse": _text(), "fraDato": "2026-07-01", "tilDato": "20260831"},
            "2026-07-01 – 2026-08-31",  # noqa: RUF001
        ),
        (None, None),
    ],
)
def test_the_period_is_words_a_person_can_place(period: Any, expected: str | None) -> None:
    (row,) = _read(_aapne(_krav(kravperiode=period))).krav
    assert row.periode == expected


def test_persons_and_account_owners_are_never_passed_on() -> None:
    masked = _forfall("2026-03-15", 10000.0)
    masked["betalingsinformasjon"]["konto"]["kontonummer"] = "******43210"
    answer = _read(_aapne(_krav(partIdentifikator=PERSON, kravforfall=[masked])))
    assert answer.krav[0].annen_part is True
    assert answer.krav[0].kontonummer is None
    assert PERSON not in repr(answer)
    assert "NAVN" not in repr(answer)


# --- Answers that are not complete --------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"skjermet": True}, ("skjermet",)),
        ({"feilmelding": [{"avvikstype": "tekniskfeil"}]}, ("teknisk_feil",)),
        ({"feilmelding": [{"avvikstype": "planlagtNedetid"}]}, ("planlagt_nedetid",)),
        ({"feilmelding": [{"avvikstype": "noe nytt"}]}, ("teknisk_feil",)),
        ({"feilmelding": {"avvikstype": "tekniskfeil"}}, ("teknisk_feil",)),
        ({"feilmelding": []}, ()),
        ({"feilmelding": None}, ()),
    ],
)
def test_what_skatteetaten_leaves_out_is_said(
    changes: dict[str, Any], expected: tuple[str, ...]
) -> None:
    answer = _read(_aapne(_krav(), **changes))
    assert len(answer.krav) == 1
    assert answer.mangler == tuple(Mangel("krav", reason) for reason in expected)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "claim",
    [
        "not an object",
        _krav(gjenstaaendeBeloep=None),
        _krav(gjenstaaendeBeloep="ti tusen"),
        _krav(gjenstaaendeBeloep=True),
        _krav(opprinneligBeloep=None),
    ],
)
def test_an_unreadable_claim_is_never_zero_kroner(claim: Any) -> None:
    answer = _read(_aapne(claim))
    assert answer.krav == ()
    assert answer.mangler == (Mangel("krav", "uleselig"),)


def test_a_claim_with_an_unreadable_date_or_interest_is_kept_and_marked() -> None:
    for changes in (
        {"kravforfall": [_forfall("snart", 10000.0)]},
        {"stipulerteRenter": "ukjent"},
        {"kravforfall": None},
    ):
        answer = _read(_aapne(_krav(**changes)))
        assert answer.krav[0].gjenstaaende_belop == Decimal("10000.00")
        assert answer.mangler == (Mangel("krav", "uleselig"),)


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {},
        {"krav": [], "innbetalinger": []},
        {"partIdentifikator": ORGNR},
        {"partIdentifikator": ORGNR, "skjermet": "false"},
        {"skjermet": False},
        _aapne(partIdentifikator=SIBLING_ORGNR),
        {**_aapne(), "aapentKravMedGjenstaaendeBeloep": {"ett": "krav"}},
    ],
)
def test_json_that_is_not_an_answer_is_not_a_company_without_claims(payload: Any) -> None:
    with pytest.raises(ske_krav.SkatteetatenKravError):
        _read(payload)


def test_an_empty_answer_in_the_right_shape_is_empty() -> None:
    answer = _read({"partIdentifikator": ORGNR, "skjermet": False})
    assert answer == ske_krav.KravSvar()


# --- Payments -----------------------------------------------------------------------


def test_payments_both_ways() -> None:
    (paid,) = ske_krav.parse_innbetalinger(_decimals(INNBETALINGER), orgnr=ORGNR).betalinger
    assert (paid.betaling_id, paid.retning) == ("inn-1234", "innbetaling")
    assert (paid.dato, paid.belop) == (date(2026, 3, 1), Decimal("1000.10"))
    assert paid.beskrivelse == "Restskatt"
    assert (paid.kid, paid.kontonummer, paid.status) == ("123456789-", "63450624804", None)
    assert "KATT" not in repr(paid)

    (refund,) = ske_krav.parse_utbetalinger(_decimals(UTBETALINGER), orgnr=ORGNR).betalinger
    assert (refund.retning, refund.belop) == ("utbetaling", Decimal("62374.00"))
    assert refund.beskrivelse == "Tilgode skatt Inntektsår 2025"
    assert (refund.kontonummer, refund.status) == (None, "under_utbetaling")


def test_an_unreadable_payment_is_marked_on_its_own_part() -> None:
    broken = {**INNBETALINGER, "innbetaling": [{"innbetalingsdato": "2026-03-01"}]}
    assert ske_krav.parse_innbetalinger(_decimals(broken), orgnr=ORGNR).mangler == (
        Mangel("innbetalinger", "uleselig"),
    )
    broken = {**UTBETALINGER, "utbetaling": [{"utbetaltBeloep": 1.0}]}
    assert ske_krav.parse_utbetalinger(_decimals(broken), orgnr=ORGNR).mangler == (
        Mangel("utbetalinger", "uleselig"),
    )


# --- Errors -------------------------------------------------------------------------


async def test_only_one_404_means_that_nothing_was_found(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    nothing = refusal(404, "KB-007")
    answer_by_endpoint(
        monkeypatch,
        ske_krav,
        {"aapnekrav": nothing, "innbetalinger": nothing, "utbetalinger": nothing},
    )
    with caplog.at_level(logging.WARNING):
        snapshot = await _snapshot()
    assert (snapshot.krav, snapshot.betalinger, snapshot.mangler) == ((), (), ())
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (404, "KB-003"),
        (404, "KB-009"),
        (404, "DAS-002"),
        (404, None),
        # The code decides together with the status, never alone.
        (500, "KB-007"),
        (500, "KB-001"),
        (500, "KB-002"),
        (401, "KB-004"),
        (403, "KB-005"),
        (403, "DAS-008"),
        (400, "KB-006"),
        (406, "KB-008"),
        (204, None),
        (302, None),
    ],
)
async def test_every_other_answer_is_a_failure_and_logs_no_upstream_text(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    status: int,
    code: str | None,
) -> None:
    seen = answer_by_endpoint(monkeypatch, ske_krav, {"aapnekrav": refusal(status, code)})
    with caplog.at_level(logging.DEBUG), pytest.raises(ske_krav.SkatteetatenKravError) as err:
        await _snapshot()
    assert (err.value.status_code, err.value.code) == (status, code)
    assert len(seen) == 1
    ours = "\n".join(
        record.getMessage() for record in caplog.records if record.name.startswith("myntos")
    )
    assert "UPSTREAM_TEXT_NOT_FOR_LOGS" not in ours + str(err.value)
    assert ORGNR not in ours


async def test_a_code_that_is_really_text_stays_out_of_the_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    body = {"kode": f"Fant ikke {PERSON}", "melding": "x", "korrelasjonsid": PERSON}
    answer_by_endpoint(monkeypatch, ske_krav, {"aapnekrav": httpx.Response(404, json=body)})
    with caplog.at_level(logging.DEBUG), pytest.raises(ske_krav.SkatteetatenKravError) as err:
        await _snapshot()
    assert err.value.code is None
    assert PERSON not in caplog.text


async def test_uuid_correlation_id_and_safe_detail_keys_are_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    corr = "13a865f5-28f9-47db-9abd-ab78977c79fe"
    body = {
        "kode": "KB-006",
        "melding": f"Ugyldig periode for {PERSON}",
        "korrelasjonsid": corr,
        "detaljer": {"fraOgMed": "bad", "unsafe key with space": "ignored"},
    }
    answer_by_endpoint(monkeypatch, ske_krav, {"aapnekrav": httpx.Response(400, json=body)})
    with caplog.at_level(logging.ERROR), pytest.raises(ske_krav.SkatteetatenKravError):
        await _snapshot()
    assert corr in caplog.text
    assert "detail_keys=fraOgMed" in caplog.text
    assert PERSON not in caplog.text
    assert "unsafe key" not in caplog.text


@pytest.mark.parametrize("content", [b"<html>", b"\xff\xfe", b"null", b'{"a": NaN}', b""])
async def test_unreadable_json_is_a_failure(
    monkeypatch: pytest.MonkeyPatch, content: bytes
) -> None:
    answer_by_endpoint(monkeypatch, ske_krav, {"aapnekrav": httpx.Response(200, content=content)})
    with pytest.raises(ske_krav.SkatteetatenKravError):
        await _snapshot()


async def test_a_payment_list_that_fails_leaves_the_claims_standing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=request)

    answer_by_endpoint(
        monkeypatch,
        ske_krav,
        {
            "aapnekrav": _ok(_aapne(_krav())),
            "innbetalinger": unreachable,
            "utbetalinger": _ok({**UTBETALINGER, "skjermet": True}),
        },
    )
    snapshot = await _snapshot()
    assert len(snapshot.krav) == 1
    assert snapshot.mangler == (
        Mangel("innbetalinger", "ikke_hentet"),
        Mangel("utbetalinger", "skjermet"),
    )


# --- The route ----------------------------------------------------------------------


def _connected(client: TestClient) -> int:
    cid = int(create_company(client)["id"])
    insert_system_user(
        client,
        cid,
        resources=(systemregister.KRAV_OG_BETALINGER_RESOURCE,),
        external_ref="myntos-krav-ref",
    )
    return cid


def test_the_route_gives_exact_totals(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = configure_env(monkeypatch)
    cid = _connected(client)
    vat = _krav(
        kravidentifikator="K-1",
        kravtype="MVA",
        opprinneligBeloep=12500.10,
        gjenstaaendeBeloep=12500.10,
        stipulerteRenter=145.20,
        kravforfall=[_forfall("2026-10-12", 12500.10, kid="000012345678")],
    )
    advance = _krav(
        kravidentifikator="K-2",
        kravtype="FORSKUDDSSKATT",
        opprinneligBeloep=20000.0,
        gjenstaaendeBeloep=10000.0,
        stipulerteRenter=None,
        kravforfall=[_forfall("2026-12-15", 10000.0, opprinneligBeloep=20000.0)],
    )
    credit = _krav(kravidentifikator="K-3", gjenstaaendeBeloep=-1200.05)
    seen = answer_by_endpoint(
        monkeypatch,
        ske_krav,
        {
            "aapnekrav": _ok(_aapne(advance, vat, credit)),
            "innbetalinger": _ok(INNBETALINGER),
            "utbetalinger": _ok(UTBETALINGER),
        },
    )
    path = f"/api/v1/companies/{cid}/skatt/krav-og-betalinger"
    response = client.get(path, params={"fra_dato": "2026-01-01", "til_dato": "2026-11-06"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["status"], body["tilgjengelig"], body["mangler"]) == ("ok", True, [])
    assert body["status_melding"] is None
    assert provider.calls == [
        {
            "scopes": [ske_krav.SCOPE],
            "consumer_org": None,
            "systemuser_org": ORGNR,
            "external_ref": "myntos-krav-ref",
        }
    ]
    assert seen[0].url.host == "kravogbetalinger.api.skatteetaten-test.no"
    # 12 500,10 + 145,20 is overdue. 10 000,00 is not yet due. 1 200,05 is a credit.
    assert body["sum_utestaaende"] == "22645.30"
    assert body["sum_forfalt"] == "12645.30"
    assert body["sum_renter"] == "145.20"
    assert body["sum_tilgode"] == "1200.05"
    assert body["netto_saldo"] == "21445.25"
    assert body["sum_innbetalinger"] == "1000.10"
    assert body["sum_utbetalinger"] == "62374.00"
    assert [(row["krav_id"], row["status"]) for row in body["krav"]] == [
        ("K-1", "forfalt"),
        ("K-2", "delvis_betalt"),
    ]
    assert body["krav"][0]["kid"] == "000012345678"
    assert body["krav"][0]["gebyr_belop"] == "0.00"

    key = agent_header(client, cid, scopes=("read",))
    assert client.get(path, headers=key).status_code == 200
    join_company(client, cid, email="leser@example.no", role="viewer")
    assert client.get(path).status_code == 200


def test_the_route_says_what_is_missing_in_both_languages(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_env(monkeypatch)
    cid = _connected(client)
    answers: dict[str, Any] = {
        "aapnekrav": _ok(_aapne(skjermet=True)),
        "innbetalinger": refusal(500, "KB-002"),
        "utbetalinger": _ok(UTBETALINGER),
    }
    answer_by_endpoint(monkeypatch, ske_krav, answers)
    path = f"/api/v1/companies/{cid}/skatt/krav-og-betalinger"
    body = client.get(path).json()
    assert (body["tilgjengelig"], body["status"]) == (True, "ufullstendig")
    assert "skjermet noen av kravene" in body["status_melding"]
    assert body["mangler"] == [
        {"omraade": "krav", "aarsak": "skjermet"},
        {"omraade": "innbetalinger", "aarsak": "ikke_hentet"},
    ]
    english = client.get(path, headers={"Accept-Language": "en"}).json()
    assert "has withheld some of the claims" in english["status_melding"]
    assert "pilot period" in english["pilot_merknad"]

    answers["aapnekrav"] = _ok(_aapne())
    body = client.get(path).json()
    assert body["status"] == "ufullstendig"
    assert body["status_melding"].startswith("Åpne krav er hentet, men listen over betalinger")


@pytest.mark.parametrize(
    ("status", "code", "outcome", "said"),
    [
        (403, "KB-005", "ingen_tilgang_pilot", "pilotperiode"),
        (403, "DAS-008", "ingen_tilgang_pilot", "pilotperiode"),
        (401, "KB-004", "ingen_tilgang_pilot", "pilotperiode"),
        (404, "KB-009", "utilgjengelig", "ikke at selskapet er uten krav"),
        (404, "KB-003", "utilgjengelig", "ikke at selskapet er uten krav"),
        (404, None, "utilgjengelig", "ikke at selskapet er uten krav"),
        (500, "KB-001", "utilgjengelig", "ikke at selskapet er uten krav"),
    ],
)
def test_a_failed_lookup_never_reads_as_nothing_owed(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    code: str | None,
    outcome: str,
    said: str,
) -> None:
    configure_env(monkeypatch)
    cid = _connected(client)
    answer_by_endpoint(monkeypatch, ske_krav, {"aapnekrav": refusal(status, code)})
    path = f"/api/v1/companies/{cid}/skatt/krav-og-betalinger"
    body = client.get(path).json()
    assert (body["tilgjengelig"], body["status"]) == (False, outcome)
    assert said in body["status_melding"]
    assert "UPSTREAM_TEXT_NOT_FOR_LOGS" not in json.dumps(body)
    english = client.get(path, headers={"Accept-Language": "en"}).json()
    assert english["status_melding"] != body["status_melding"]


def test_the_route_without_access_and_with_a_wrong_period(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = int(create_company(client)["id"])
    path = f"/api/v1/companies/{cid}/skatt/krav-og-betalinger"
    for start, end in (
        ("2026-11-01", "2026-01-01"),
        ("2025-01-01", "2026-11-06"),
        # 366 inclusive days (end - 365 days through end) must be rejected before Skatteetaten.
        ("2025-11-06", "2026-11-06"),
    ):
        refused = client.get(path, params={"fra_dato": start, "til_dato": end})
        assert (refused.status_code, refused.json()["code"]) == (422, "invalid_krav_period")

    assert client.get(path).json()["status"] == "ikke_konfigurert"
    configure_env(monkeypatch)
    assert client.get(path).json()["status"] == "mangler_systembruker"
    insert_system_user(client, cid, resources=(systemregister.KRAV_OG_BETALINGER_RESOURCE,))
    configure_env(monkeypatch, fail_token=True)
    seen = answer_by_endpoint(monkeypatch, ske_krav, {})
    assert client.get(path).json()["status"] == "utilgjengelig"
    assert seen == []


def test_default_route_window_is_365_inclusive_days(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_env(monkeypatch)
    cid = _connected(client)
    seen = answer_by_endpoint(
        monkeypatch,
        ske_krav,
        {
            "aapnekrav": _ok(_aapne()),
            "innbetalinger": _ok(INNBETALINGER),
            "utbetalinger": _ok(UTBETALINGER),
        },
    )
    body = client.get(f"/api/v1/companies/{cid}/skatt/krav-og-betalinger").json()
    assert (body["status"], body["fra_dato"], body["til_dato"]) == (
        "ok",
        "2025-11-07",
        "2026-11-06",
    )
    payment_urls = {str(req.url) for req in seen[1:]}
    expected_period = "?fraOgMed=2025-11-07&tilOgMed=2026-11-06"
    assert all(url.endswith(expected_period) for url in payment_urls)


async def test_tax_reconciliation_leap_year_stays_within_365_inclusive_days(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_periods: list[tuple[date | None, date | None]] = []

    async def fetch(
        _db: Any,
        *,
        today: date,
        fra_dato: date | None = None,
        til_dato: date | None = None,
        **_kwargs: Any,
    ) -> krav_domain.KravOversikt:
        seen_periods.append((fra_dato, til_dato))
        start, end = krav_domain.validate_period(today=today, fra_dato=fra_dato, til_dato=til_dato)
        return krav_domain.summarize_snapshot(
            _snapshot_of(), today=today, fra_dato=start, til_dato=end
        )

    monkeypatch.setattr(krav_domain, "fetch_for_company", fetch)
    zero = Decimal("0.00")
    check, _details = await payroll_tax._check_tax(
        None,  # type: ignore[arg-type]
        Company(name="Skuddår AS", organisation_form="AS"),
        year=2024,
        as_of=date(2024, 12, 31),
        today=date(2024, 12, 31),
        tax_balances=TaxBalancesSnapshot(
            as_of=date(2024, 12, 31),
            account_2500_provision=zero,
            account_2540_advance_tax=zero,
        ),
        include_skatteetaten=True,
    )
    assert check.status == "avstemt"
    assert seen_periods == [(date(2024, 1, 2), date(2024, 12, 31))]


def test_no_database_connection_is_held_during_the_lookup(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_env(monkeypatch)
    cid = _connected(client)
    released: list[bool] = []

    async def spy(db: Any) -> None:
        await db.commit()
        released.append(db.in_transaction())

    monkeypatch.setattr(krav_domain, "release_db_before_io", spy)

    def answer(_request: httpx.Request) -> httpx.Response:
        assert released == [False]
        return refusal(404, "KB-007")

    answer_by_endpoint(
        monkeypatch,
        ske_krav,
        {"aapnekrav": answer, "innbetalinger": answer, "utbetalinger": answer},
    )
    body = client.get(f"/api/v1/companies/{cid}/skatt/krav-og-betalinger").json()
    assert (body["status"], body["krav"]) == ("ok", [])


# --- The open claims for a later check ----------------------------------------------


def _snapshot_of(*claims: dict[str, Any], **changes: Any) -> KravOgBetalingerSnapshot:
    answer = _read(_aapne(*claims, **changes))
    return KravOgBetalingerSnapshot(
        orgnr=ORGNR,
        hentet_tidspunkt=datetime(2026, 11, 6, tzinfo=UTC),
        krav=answer.krav,
        betalinger=(),
        tilgode=answer.tilgode,
        mangler=answer.mangler,
    )


def test_open_claims_are_grouped_by_type_and_period() -> None:
    period = {"periodeBeskrivelse": _text(("nb", "4. termin")), "aar": "2026"}
    claims = krav_domain.open_claims(
        _snapshot_of(
            _krav(
                kravidentifikator="K-1",
                kravtype="MVA",
                kravperiode=period,
                gjenstaaendeBeloep=300.5,
                stipulerteRenter=1.5,
                kravforfall=[_forfall("2026-10-12", 300.5)],
            ),
            _krav(
                kravidentifikator="K-2",
                kravtype="MVA",
                kravperiode=period,
                gjenstaaendeBeloep=700,
                stipulerteRenter=2,
                kravforfall=[_forfall("2026-10-12", 200), _forfall("2026-08-31", 500)],
            ),
            _krav(partIdentifikator=PERSON),
            _krav(kravidentifikator="K-4", gjenstaaendeBeloep=-50.0),
        )
    )
    assert claims.komplett is True
    owner, vat = claims.krav
    assert (owner.kravtype, owner.annen_part) == ("RESTSKATT", True)
    assert (vat.kravtype, vat.periode, vat.annen_part) == ("MVA", "4. termin 2026", False)
    assert (vat.belop, vat.renter) == (Decimal("1000.50"), Decimal("3.50"))
    assert [(part.forfallsdato, part.belop) for part in vat.forfall] == [
        (date(2026, 8, 31), Decimal("500.00")),
        (date(2026, 10, 12), Decimal("500.50")),
    ]


def test_open_claims_say_when_they_are_not_all_there() -> None:
    shielded = krav_domain.open_claims(_snapshot_of(skjermet=True))
    assert (shielded.komplett, shielded.aarsaker, shielded.krav) == (False, ("skjermet",), ())
    snapshot = _snapshot_of()
    only_payments_missing = KravOgBetalingerSnapshot(
        orgnr=snapshot.orgnr,
        hentet_tidspunkt=snapshot.hentet_tidspunkt,
        krav=(),
        betalinger=(),
        tilgode=(),
        mangler=(Mangel("innbetalinger", "ikke_hentet"),),
    )
    assert krav_domain.open_claims(only_payments_missing).komplett is True


# --- The reconciliation report ------------------------------------------------------


@pytest.mark.parametrize("form", ["AS", "ENK"])
@pytest.mark.parametrize(
    ("claims", "changes", "expected"),
    [
        ((), {}, "avstemt"),
        ((), {"skjermet": True}, "mangler_grunnlag"),
        ((_krav(),), {"skjermet": True}, "avvik"),
    ],
)
async def test_the_tax_check_is_never_reconciled_on_an_incomplete_answer(
    monkeypatch: pytest.MonkeyPatch,
    form: str,
    claims: tuple[dict[str, Any], ...],
    changes: dict[str, Any],
    expected: str,
) -> None:
    async def fetch(_db: Any, *, today: date, **_kwargs: Any) -> krav_domain.KravOversikt:
        # Overdue is judged by today, also when the report is for an earlier date.
        assert today == TODAY
        return krav_domain.summarize_snapshot(
            _snapshot_of(*claims, **changes), today=today, fra_dato=FROM, til_dato=TODAY
        )

    monkeypatch.setattr(krav_domain, "fetch_for_company", fetch)
    zero = Decimal("0.00")
    check, _details = await payroll_tax._check_tax(
        None,  # type: ignore[arg-type]
        Company(name="Fjordferje", organisation_form=form),
        year=2026,
        as_of=date(2026, 6, 30),
        today=TODAY,
        tax_balances=TaxBalancesSnapshot(
            as_of=date(2026, 6, 30),
            account_2500_provision=zero,
            account_2540_advance_tax=zero,
        ),
        include_skatteetaten=True,
    )
    assert check.status == expected
    assert check.difference is None
    for text in (check.summary, *check.issues):
        english = localize_text(text, language="en")
        assert english != text
        assert not looks_like_untranslated_norwegian(english)
    if changes:
        assert any("skjermet" in issue for issue in check.issues)
        assert check.reference_balance is None
    else:
        assert check.summary.endswith("Kravene er slik de står i dag, ikke per 30.06.2026.")
