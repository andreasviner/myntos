"""Skatteetaten Frister: the client, the overlay on the computed list, and the route.

The answers follow the example in Skatteetaten's own documentation (version
1.0.0) or are invented. No real network request is ever made.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.api.v1 import frister as frister_api
from myntos.core.config import Settings
from myntos.domain.frister import service as frister_service
from myntos.domain.frister import skatteetaten_overlay as overlay
from myntos.domain.frister.rules import Kind, Recipient
from myntos.domain.frister.types import Frist, FristKilde
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import frister as ske_frister
from myntos.integrations.skatteetaten.frister import SkatteetatenFrist
from tests._skatteetaten_stub import (
    ORGNR,
    SIBLING_ORGNR,
    answer_by_endpoint,
    configure_env,
    create_company,
    refusal,
)
from tests.conftest import agent_header, insert_system_user

TODAY = date(2026, 11, 6)
UNTIL = date(2027, 11, 6)
PROD = Settings(skatteetaten_api_base_url="https://api.skatteetaten.no")


@pytest.fixture(autouse=True)
def fixed_dates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(frister_api, "_today", lambda: TODAY)


def _row(title: str, day: str, kind: str = "rapporteringskrav", text: str = "") -> dict[str, Any]:
    return {
        "tittel": title,
        "aktivitetsbeskrivelse": text,
        "aktivitetstype": kind,
        "frist": day,
    }


def _source(name: str, *rows: dict[str, Any], status: Any = "OK") -> dict[str, Any]:
    return {"kilde": name, "status": status, "frister": list(rows)}


def _body(*sources: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {"virksomhet": ORGNR, "kilder": list(sources), **changes}


def _ok(payload: Any) -> httpx.Response:
    return httpx.Response(200, json=payload)


DOCUMENTED = _row(
    "Husk å levere skattemeldingen for selskap.",
    "2026-05-31",
    text="Det er mulig å søke utsatt frist.",
)


# --- The client ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        (PROD, "https://frister.api.skatteetaten.no/v1"),
        (
            Settings(skatteetaten_api_base_url="https://api-test.sits.no"),
            "https://frister.api.skatteetaten-test.no/v1",
        ),
        (
            Settings(skatteetaten_frister_api_base_url="https://frister.api.skatteetaten.no/v1/"),
            "https://frister.api.skatteetaten.no/v1",
        ),
        (
            Settings(skatteetaten_frister_api_base_url="https://api-test.sits.no"),
            "https://frister.api.skatteetaten-test.no/v1",
        ),
        (
            Settings(skatteetaten_frister_api_base_url="https://deadlines.example.test/x"),
            "https://deadlines.example.test/x",
        ),
    ],
)
def test_the_api_has_its_own_host_in_each_environment(settings: Settings, expected: str) -> None:
    assert ske_frister.base_url(settings) == expected


def test_no_host_is_guessed_when_nothing_is_configured() -> None:
    assert ske_frister.is_configured(Settings()) is False
    with pytest.raises(ske_frister.SkatteetatenFristerNotConfiguredError):
        ske_frister.base_url(Settings())


async def test_both_endpoints_are_called_with_the_exact_path_and_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = answer_by_endpoint(
        monkeypatch,
        ske_frister,
        {
            "kommende": _ok(_body(_source("skatt", DOCUMENTED))),
            "forfalte": _ok(_body(_source("merverdiavgift", _row("Mva", "20260610")))),
        },
    )
    answer = await ske_frister.fetch_frister(
        "tok-123", orgnr=ORGNR, from_date=TODAY, to_date=UNTIL, settings=PROD
    )
    root = f"https://frister.api.skatteetaten.no/v1/regnskapssystem/{ORGNR}"
    assert [str(request.url) for request in seen] == [
        f"{root}/kommende?fraOgMed=2026-11-06&tilOgMed=2027-11-06",
        f"{root}/forfalte",
    ]
    assert {request.headers["authorization"] for request in seen} == {"Bearer tok-123"}
    assert answer.mangler == ()
    assert answer.frister == (
        SkatteetatenFrist(
            omraade="skatt",
            aktivitetstype="rapporteringskrav",
            fristdato=date(2026, 5, 31),
            tittel="Husk å levere skattemeldingen for selskap.",
            beskrivelse="Det er mulig å søke utsatt frist.",
        ),
        SkatteetatenFrist(
            omraade="merverdiavgift",
            aktivitetstype="rapporteringskrav",
            fristdato=date(2026, 6, 10),
            tittel="Mva",
            forfalt=True,
        ),
    )


async def test_a_longer_period_or_another_identifier_never_leaves_myntos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = answer_by_endpoint(monkeypatch, ske_frister, {})
    with pytest.raises(ValueError, match="one year"):
        await ske_frister.fetch_kommende(
            "tok", orgnr=ORGNR, from_date=TODAY, to_date=date(2028, 1, 1), settings=PROD
        )
    with pytest.raises(ske_frister.SkatteetatenFristerError):
        await ske_frister.fetch_forfalte("tok", orgnr="04827896468", settings=PROD)
    assert seen == []


@pytest.mark.parametrize(
    ("source", "kept", "missing"),
    [
        (_source("skatt", DOCUMENTED), 1, ()),
        (_source("skatt", DOCUMENTED, status="ok"), 1, ()),
        (_source("skatt", status="Feilet"), 0, ("skatt",)),
        # A failed source can still hold some rows. They are real, but not all.
        (_source("merverdiavgift", DOCUMENTED, status="Feilet"), 1, ("merverdiavgift",)),
        (_source("skatt", DOCUMENTED, status=None), 1, ("skatt",)),
        (_source("skatt", _row("Uten dato", "snart")), 0, ("skatt",)),
        (_source("noe nytt", status="Feilet"), 0, ("ukjent",)),
        ({"kilde": "skatt", "status": "OK"}, 0, ("skatt",)),
    ],
)
def test_a_source_that_failed_is_not_a_source_without_deadlines(
    source: dict[str, Any], kept: int, missing: tuple[str, ...]
) -> None:
    answer = ske_frister.parse_frister_response(_body(source), orgnr=ORGNR)
    assert (len(answer.frister), answer.mangler) == (kept, missing)


@pytest.mark.parametrize(
    "payload", [None, [], {}, {"frister": []}, {"kilder": None}, _body(virksomhet=SIBLING_ORGNR)]
)
def test_json_that_is_not_an_answer_is_a_failure(payload: Any) -> None:
    with pytest.raises(ske_frister.SkatteetatenFristerError):
        ske_frister.parse_frister_response(payload, orgnr=ORGNR)


async def test_only_one_404_means_that_there_are_no_deadlines(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    nothing = refusal(404, "FRI-007")
    answer_by_endpoint(monkeypatch, ske_frister, {"kommende": nothing, "forfalte": nothing})
    with caplog.at_level(logging.WARNING):
        answer = await ske_frister.fetch_frister(
            "tok", orgnr=ORGNR, from_date=TODAY, to_date=UNTIL, settings=PROD
        )
    assert answer == ske_frister.FristerSvar()
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (404, "FRI-003"),
        (404, "DAS-002"),
        (404, None),
        (500, "FRI-007"),
        (500, "FRI-001"),
        (500, "FRI-002"),
        (401, "FRI-004"),
        (403, "FRI-005"),
        (403, "FRI-009"),
        (400, "FRI-006"),
        (406, "FRI-008"),
        (204, None),
    ],
)
async def test_every_other_answer_is_a_failure_and_logs_no_upstream_text(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    status: int,
    code: str | None,
) -> None:
    answer_by_endpoint(monkeypatch, ske_frister, {"kommende": refusal(status, code)})
    with (
        caplog.at_level(logging.DEBUG),
        pytest.raises(ske_frister.SkatteetatenFristerError) as err,
    ):
        await ske_frister.fetch_kommende(
            "tok", orgnr=ORGNR, from_date=TODAY, to_date=UNTIL, settings=PROD
        )
    assert (err.value.status_code, err.value.code) == (status, code)
    ours = "\n".join(
        record.getMessage() for record in caplog.records if record.name.startswith("myntos")
    )
    assert "UPSTREAM_TEXT_NOT_FOR_LOGS" not in ours + str(err.value)
    assert ORGNR not in ours


@pytest.mark.parametrize("content", [b"<html>", b"\xff\xfe", b"null", b""])
async def test_unreadable_json_is_a_failure(
    monkeypatch: pytest.MonkeyPatch, content: bytes
) -> None:
    answer_by_endpoint(monkeypatch, ske_frister, {"forfalte": httpx.Response(200, content=content)})
    with pytest.raises(ske_frister.SkatteetatenFristerError):
        await ske_frister.fetch_forfalte("tok", orgnr=ORGNR, settings=PROD)


# --- The overlay --------------------------------------------------------------------


def _computed(
    kind: Kind,
    deadline: date,
    label: str,
    *,
    done: bool | None = None,
    **changes: Any,
) -> Frist:
    return Frist(
        kind=kind,
        deadline=deadline,
        label=label,
        year=2026,
        recipient=Recipient.SKATTEETATEN,
        files_from_myntos=True,
        done=done,
        **changes,
    )


def _remote(
    day: date,
    title: str = "Lever mva-meldingen",
    omraade: Any = "merverdiavgift",
    kind: Any = "rapporteringskrav",
    **changes: Any,
) -> SkatteetatenFrist:
    return SkatteetatenFrist(
        omraade=omraade, aktivitetstype=kind, fristdato=day, tittel=title, **changes
    )


TERM_5 = _computed(Kind.MVA_MELDING, date(2026, 12, 10), "5. termin", done=False, termin=5)
TERM_6 = _computed(Kind.MVA_MELDING, date(2027, 2, 10), "6. termin", done=False, termin=6)


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (_remote(TODAY), Kind.MVA_MELDING),
        (_remote(TODAY, "Skattemelding for merverdiavgift"), Kind.MVA_MELDING),
        (_remote(TODAY, DOCUMENTED["tittel"], "skatt"), Kind.SKATTEMELDING),
        (_remote(TODAY, "Betal mva", kind="betalingskrav"), Kind.ANNEN_SKATTEFRIST),
        (_remote(TODAY, "Forskuddsskatt", "skatt", "betalingskrav"), Kind.FORSKUDDSSKATT),
        (_remote(TODAY, "Noe annet", "skatt"), Kind.ANNEN_SKATTEFRIST),
        (_remote(TODAY, "Noe nytt", "ukjent", "ukjent"), Kind.ANNEN_SKATTEFRIST),
    ],
)
def test_the_source_the_type_and_the_title_say_which_duty_it_is(
    item: SkatteetatenFrist, expected: Kind
) -> None:
    assert overlay.kind_of(item) is expected


def test_an_equal_date_confirms_and_a_later_one_moves() -> None:
    """The extension of the 5th term must not be taken for the 6th, whatever the order."""
    remote = [_remote(date(2026, 12, 20)), _remote(date(2027, 2, 10))]
    for order in (remote, remote[::-1]):
        fifth, sixth = overlay.merge_skatteetaten_frister([TERM_5, TERM_6], order, TODAY)
        assert (fifth.termin, fifth.deadline) == (5, date(2026, 12, 20))
        assert fifth.opprinnelig_frist == date(2026, 12, 10)
        assert fifth.note == "Skatteetaten oppgir en senere frist enn den vanlige (10.12.2026)."
        assert (sixth.termin, sixth.deadline, sixth.note) == (6, date(2027, 2, 10), None)
        assert {fifth.kilde, sixth.kilde} == {FristKilde.SKATTEETATEN}
        # Skatteetaten does not say whether a duty is met, so that stands as it was.
        assert (fifth.done, fifth.done_by) == (False, None)


def test_a_date_moved_off_a_weekend_is_confirmed_by_either_date() -> None:
    row = _computed(
        Kind.SKATTEMELDING,
        date(2027, 6, 1),
        "Skattemeldingen",
        opprinnelig_frist=date(2027, 5, 31),
        flyttet_grunn="mandag",
    )
    for day in (date(2027, 5, 31), date(2027, 6, 1)):
        (merged,) = overlay.merge_skatteetaten_frister(
            [row], [_remote(day, DOCUMENTED["tittel"], "skatt")], TODAY
        )
        assert (merged.deadline, merged.kilde) == (row.deadline, FristKilde.SKATTEETATEN)
        assert (merged.flyttet_grunn, merged.note) == ("mandag", None)


def test_two_returns_on_the_same_date_are_both_confirmed_once() -> None:
    rows = [
        _computed(Kind.MVA_MELDING, date(2026, 12, 10), "Alminnelig", naering="alminnelig"),
        _computed(Kind.MVA_MELDING, date(2026, 12, 10), "Primær", naering="primaernaering"),
    ]
    merged = overlay.merge_skatteetaten_frister(rows, [_remote(date(2026, 12, 10))] * 2, TODAY)
    assert [row.label for row in merged] == ["Alminnelig", "Primær"]
    assert all(row.kilde == FristKilde.SKATTEETATEN for row in merged)


def test_a_deadline_without_a_computed_row_is_added_in_skatteetatens_words() -> None:
    item = _remote(
        date(2026, 12, 20), "Svar på varsel", "skatt", "dokumentasjonskrav", beskrivelse="Se brev."
    )
    first, added = overlay.merge_skatteetaten_frister([TERM_5], [item, item], TODAY)
    assert first == TERM_5
    assert (added.kind, added.label, added.note) == (
        Kind.ANNEN_SKATTEFRIST,
        "Svar på varsel",
        "Se brev.",
    )
    assert (added.done, added.files_from_myntos) == (None, False)


def test_a_passed_deadline_is_never_called_missed_on_skatteetatens_word_alone() -> None:
    """The spec does not say whether the list leaves out what has been delivered."""
    known = _computed(Kind.MVA_MELDING, date(2026, 6, 10), "2. termin", done=False, termin=2)
    merged = overlay.merge_skatteetaten_frister(
        [known, TERM_5],
        [
            _remote(date(2026, 6, 10), forfalt=True),
            _remote(date(2026, 8, 31), forfalt=True),
            _remote(date(2024, 4, 10), forfalt=True),
        ],
        TODAY,
    )
    assert [row.deadline for row in merged] == [
        date(2026, 6, 10),
        date(2026, 8, 31),
        date(2026, 12, 10),
    ]
    # Known by Myntos to be missing: still missed, and now confirmed.
    assert merged[0].is_overdue(TODAY) is True
    assert merged[0].kilde == FristKilde.SKATTEETATEN
    # Only on Skatteetaten's list: shown, with what to make of it.
    assert merged[1].is_overdue(TODAY) is False
    assert merged[1].done is None
    assert "Er den levert, trenger du ikke gjøre noe" in (merged[1].note or "")


# --- The route ----------------------------------------------------------------------


def _connected(client: TestClient) -> int:
    cid = int(create_company(client)["id"])
    insert_system_user(
        client,
        cid,
        resources=(systemregister.FRISTER_RESOURCE,),
        external_ref="myntos-frister-ref",
    )
    return cid


def test_the_default_call_never_asks_skatteetaten(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = configure_env(monkeypatch)
    cid = _connected(client)
    seen = answer_by_endpoint(monkeypatch, ske_frister, {})
    body = client.get(f"/api/v1/companies/{cid}/frister").json()
    assert body["skatteetaten_status"] == "ikke_hentet"
    assert body["skatteetaten_systembruker_klar"] is True
    assert body["skatteetaten_mangler"] == []
    assert {row["kilde"] for row in body["frister"]} == {"beregnet"}
    assert (provider.calls, seen) == ([], [])


def test_the_route_lays_skatteetatens_dates_over_the_computed_ones(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = configure_env(monkeypatch)
    cid = _connected(client)
    released: list[bool] = []

    async def spy(db: Any) -> None:
        await db.commit()
        released.append(db.in_transaction())

    monkeypatch.setattr(frister_service, "release_db_before_io", spy)
    coming = _body(
        _source(
            "skatt",
            _row(DOCUMENTED["tittel"], "2027-06-30"),
            _row("Svar på varsel om skjønnsfastsetting", "2026-12-20", "dokumentasjonskrav"),
        ),
        _source("merverdiavgift", _row("Lever mva-meldingen", "2026-12-10")),
    )

    def kommende(_request: httpx.Request) -> httpx.Response:
        assert released == [False]
        return _ok(coming)

    seen = answer_by_endpoint(
        monkeypatch, ske_frister, {"kommende": kommende, "forfalte": refusal(404, "FRI-007")}
    )
    path = f"/api/v1/companies/{cid}/frister"
    response = client.get(path, params={"fra_skatteetaten": "true"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["skatteetaten_status"], body["skatteetaten_melding"]) == ("hentet", None)
    assert body["skatteetaten_mangler"] == []
    assert provider.calls == [
        {
            "scopes": [ske_frister.SCOPE],
            "consumer_org": None,
            "systemuser_org": ORGNR,
            "external_ref": "myntos-frister-ref",
        }
    ]
    assert seen[0].url.host == "frister.api.skatteetaten-test.no"
    assert dict(seen[0].url.params) == {"fraOgMed": "2026-11-06", "tilOgMed": "2027-11-06"}

    rows = {row["label"]: row for row in body["frister"]}
    skatt = rows["Skattemeldingen for 2026"]
    assert (skatt["deadline"], skatt["opprinnelig_frist"]) == ("2027-06-30", "2027-05-31")
    assert (skatt["kilde"], skatt["done"]) == ("skatteetaten", None)
    mva = rows["Mva-melding for 5. termin 2026 (september-oktober)"]
    assert (mva["deadline"], mva["kilde"]) == ("2026-12-10", "skatteetaten")
    extra = rows["Svar på varsel om skjønnsfastsetting"]
    assert (extra["kind"], extra["kilde"]) == ("annen_skattefrist", "skatteetaten")
    assert rows["Årsregnskapet for 2026"]["kilde"] == "beregnet"

    released.clear()
    key = agent_header(client, cid, scopes=("read",))
    assert client.get(path, params={"fra_skatteetaten": "true"}, headers=key).status_code == 200


@pytest.mark.parametrize(
    ("kommende", "forfalte", "missing", "said"),
    [
        (
            _ok(_body(_source("skatt", status="Feilet"), _source("merverdiavgift"))),
            refusal(404, "FRI-007"),
            ["skatt"],
            "ikke alle fristene for skatt",
        ),
        (
            _ok(_body(_source("skatt"), _source("merverdiavgift", status="Feilet"))),
            refusal(404, "FRI-007"),
            ["merverdiavgift"],
            "ikke alle fristene for mva",
        ),
        (
            _ok(_body(_source("skatt", status="Feilet"))),
            refusal(500, "FRI-002"),
            ["skatt", "forfalte"],
            "ikke alle fristene for skatt",
        ),
        (
            _ok(_body(_source("skatt"))),
            refusal(404, "FRI-003"),
            ["forfalte"],
            "ikke listen over frister som er gått ut",
        ),
    ],
)
def test_the_route_says_what_is_missing_in_both_languages(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    kommende: httpx.Response,
    forfalte: httpx.Response,
    missing: list[str],
    said: str,
) -> None:
    configure_env(monkeypatch)
    cid = _connected(client)
    answer_by_endpoint(monkeypatch, ske_frister, {"kommende": kommende, "forfalte": forfalte})
    path = f"/api/v1/companies/{cid}/frister"
    params = {"fra_skatteetaten": "true"}
    body = client.get(path, params=params).json()
    assert body["skatteetaten_status"] == "delvis_hentet"
    assert body["skatteetaten_mangler"] == missing
    assert said in body["skatteetaten_melding"]
    assert len(body["frister"]) > 0
    english = client.get(path, params=params, headers={"Accept-Language": "en"}).json()
    assert "Skatteetaten" in english["skatteetaten_melding"]
    assert english["skatteetaten_melding"] != body["skatteetaten_melding"]


def test_the_computed_list_stands_when_skatteetaten_cannot_be_asked(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = int(create_company(client)["id"])
    path = f"/api/v1/companies/{cid}/frister"
    params = {"fra_skatteetaten": "true"}

    def status_and_text(language: str = "nb") -> tuple[str, str]:
        response = client.get(path, params=params, headers={"Accept-Language": language})
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["frister"]) > 0
        assert "UPSTREAM_TEXT_NOT_FOR_LOGS" not in response.text
        return body["skatteetaten_status"], body["skatteetaten_melding"]

    assert status_and_text()[0] == "ikke_konfigurert"
    configure_env(monkeypatch)
    assert status_and_text()[0] == "mangler_systembruker"
    insert_system_user(client, cid, resources=(systemregister.FRISTER_RESOURCE,))

    for answer, text in (
        (refusal(403, "FRI-005"), "levert minst en melding"),
        (refusal(404, "FRI-003"), "Klarte ikke å hente frister"),
        (refusal(404), "Klarte ikke å hente frister"),
        (refusal(500, "FRI-001"), "Klarte ikke å hente frister"),
    ):
        answer_by_endpoint(monkeypatch, ske_frister, {"kommende": answer})
        status, message = status_and_text()
        assert status == "utilgjengelig"
        assert text in message
        assert status_and_text("en")[1] != message

    nothing = refusal(404, "FRI-007")
    answer_by_endpoint(monkeypatch, ske_frister, {"kommende": nothing, "forfalte": nothing})
    status, message = status_and_text()
    assert status == "hentet"
    assert "ingen egne frister" in message
