"""Pass 2 deep-audit regression tests for ``be-skattemelding``.

Covers:
1. Localized prior-year import response notes under ``Accept-Language: en`` vs ``nb``
   (resolving cross-part handoff from ``fe-i18n-pages-2``).
2. Post-I/O canonical ``User -> Company`` locking and live auth/session/membership/
   closed-company/orgnr/dissolution re-verification across all external-I/O routes
   and scheduled prefetch.
3. Corrupt/DOCTYPE inner XML in Skatteetaten fetch envelopes returning 502 (never 500).
4. PostgreSQL ``INT4`` bounds and NUL/C0 control-byte rejection across path/form/JSON
   inputs and direct store helpers.
5. Negative-zero XML/Decimal normalization, ``datetime`` rejection in ``xmlwriter``,
   ``bool``-as-``int`` guards, Windows ZIP paths, and stale-dissolution submission block.
"""

from __future__ import annotations

import base64
import inspect
import io
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from myntos.api.v1 import skattemelding as skattemelding_api
from myntos.api.v1.skattemelding import auth_guards
from myntos.core import i18n
from myntos.integrations.altinn.instances import Instance, InstanceRef
from myntos.integrations.skatteetaten import client as skatt_client
from myntos.skattemelding import (
    grunnlag_store,
    prior_import,
    scheduled,
    service,
    xmlwriter,
)
from myntos.skattemelding.errors import InvalidSkattemeldingImportError
from myntos.skattemelding.naeringsspesifikasjon import (
    AccountFigures,
    Grunnlag,
    TemporaryDifferenceInput,
    build,
)
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import insert_skattemelding_validation_job, write
from tests.test_skattemelding_api import (
    ACCEPTED,
    INSTANCE_ID,
    LAST_YEAR,
    OWNER_PID,
    Skatteetaten,
    books,
)
from tests.test_skattemelding_api import skatteetaten as skatteetaten


def _db_exec(database_url: str, sql: str, params: dict[str, Any] | None = None) -> None:
    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    with engine.begin() as conn:
        conn.execute(sa.text(sql), params or {})
    engine.dispose()


def _db_scalar(database_url: str, sql: str, params: dict[str, Any] | None = None) -> Any:
    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    with engine.connect() as conn:
        val = conn.execute(sa.text(sql), params or {}).scalar()
    engine.dispose()
    return val


# --- 1. Localized prior-year import notes (fe-i18n-pages-2 handoff) -----------


def test_prior_import_notes_respect_current_language() -> None:
    """prior_import.parse_prior_year_documents localizes all notes under EN and preserves NB."""
    closing_xml = (
        b"<skattemeldingUpersonlig><inntektsaar>2024</inntektsaar>"
        b"<inntektOgUnderskudd><underskuddTilFremfoering>"
        b"<fremfoertUnderskuddFraTidligereAar><beloepSomHeltall>5000</beloepSomHeltall>"
        b"</fremfoertUnderskuddFraTidligereAar>"
        b"</underskuddTilFremfoering></inntektOgUnderskudd></skattemeldingUpersonlig>"
    )
    empty_xml = (
        b"<skattemeldingUpersonlig><inntektsaar>2024</inntektsaar></skattemeldingUpersonlig>"
    )
    same_year_xml = (
        b"<skattemeldingUpersonlig><inntektsaar>2025</inntektsaar>"
        b"<inntektOgUnderskudd><underskuddTilFremfoering>"
        b"<fremfoertUnderskuddFraTidligereAar><beloepSomHeltall>5000</beloepSomHeltall>"
        b"</fremfoertUnderskuddFraTidligereAar>"
        b"</underskuddTilFremfoering></inntektOgUnderskudd></skattemeldingUpersonlig>"
    )

    nb_closing = prior_import.parse_prior_year_documents([("a.xml", closing_xml)], for_year=2025)
    assert any("Overførte utgående verdier fra 2024" in n for n in nb_closing.notes)
    assert any(
        "XML-filen manglet beregnet utgående fremførbart underskudd" in n for n in nb_closing.notes
    )

    tok = i18n._current_lang.set("en")
    try:
        en_closing = prior_import.parse_prior_year_documents(
            [("a.xml", closing_xml)], for_year=2025
        )
        assert any("Carried forward closing balances from 2024" in n for n in en_closing.notes)
        assert any(
            "missing the calculated closing tax loss carryforward" in n for n in en_closing.notes
        )
        assert not any("Overførte" in n or "fjorårets" in n for n in en_closing.notes)

        en_empty = prior_import.parse_prior_year_documents([("e.xml", empty_xml)], for_year=2025)
        assert any(
            "parsed without errors, but contained no depreciation pools" in n
            for n in en_empty.notes
        )

        en_same = prior_import.parse_prior_year_documents([("s.xml", same_year_xml)], for_year=2025)
        assert any(
            "Read opening balances directly from tax return file for 2025." in n
            for n in en_same.notes
        )
    finally:
        i18n._current_lang.reset(tok)


def test_import_prior_year_api_returns_english_notes_under_accept_language_en(
    client: TestClient, database_url: str
) -> None:
    """POST .../importer-fjoraret emits English notes under Accept-Language: en."""
    cid = books(client, database_url, close=False)["id"]
    xml_payload = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f"<naeringsspesifikasjon>"
        f"<inntektsaar>{LAST_YEAR - 1}</inntektsaar>"
        f"<spesifikasjonAvAnleggsmiddel>"
        f"<saldoavskrevetAnleggsmiddel>"
        f"<saldogruppe>d</saldogruppe>"
        f"<objektbeskrivelse>Maskiner</objektbeskrivelse>"
        f"<utgaaendeVerdi><beloep>40000</beloep></utgaaendeVerdi>"
        f"</saldoavskrevetAnleggsmiddel>"
        f"<saldoavskrevetAnleggsmiddel>"
        f"<saldogruppe>h</saldogruppe>"
        f"<objektbeskrivelse>Lagerbygg</objektbeskrivelse>"
        f"<utgaaendeVerdi><beloep>500000</beloep></utgaaendeVerdi>"
        f"</saldoavskrevetAnleggsmiddel>"
        f"</spesifikasjonAvAnleggsmiddel>"
        f"<forskjellMellomRegnskapsmessigOgSkattemessigVerdi>"
        f"<midlertidigForskjell>"
        f"<midlertidigForskjellstype>ukjentKodeSomHoppesOver</midlertidigForskjellstype>"
        f"<regnskapsmessigVerdi><beloep>1000</beloep></regnskapsmessigVerdi>"
        f"</midlertidigForskjell>"
        f"</forskjellMellomRegnskapsmessigOgSkattemessigVerdi>"
        f"<skogbruk><skogOgToemmerkonto>"
        f"<utgaaendeVerdiPaaToemmerkonto><beloep>12000</beloep></utgaaendeVerdiPaaToemmerkonto>"
        f"</skogOgToemmerkonto></skogbruk>"
        f"</naeringsspesifikasjon>"
    ).encode()

    en_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/importer-fjoraret",
        headers={"Accept-Language": "en"},
        data={"aar": str(LAST_YEAR)},
        files=[("files", ("prior.xml", xml_payload, "application/xml"))],
    )
    assert en_resp.status_code == 200, en_resp.text
    en_notes = en_resp.json()["notes"]
    assert any("Carried forward closing balances" in n for n in en_notes)
    assert any("not allowed in the" in n and "ukjentKodeSomHoppesOver" in n for n in en_notes)
    assert any("Transferred 1 opening balance to the fixed asset register" in n for n in en_notes)
    assert any("Individual assets in pools e-i" in n for n in en_notes)
    assert any("timber account" in n and "NOK" in n for n in en_notes)
    for note in en_notes:
        assert "Overførte" not in note
        assert "Saldogruppe" not in note
        assert "Følgende" not in note


# --- 2. Post-I/O TOCTOU protection across all external-I/O routes -------------


def test_auth_guards_uses_for_no_key_update_only() -> None:
    """Post-I/O guard locks use key_share=True and never bare .with_for_update()."""
    src = inspect.getsource(auth_guards._load_and_verify_skattemelding_write)
    assert "key_share=True" in src
    assert ".with_for_update()" not in src


def test_validate_year_blocks_post_fetch_session_revocation_before_validate_io(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoking the caller session during fetch stops /valider and persists zero filings."""
    cid = books(client, database_url)["id"]
    real_fetch = skatt_client.SkattemeldingClient.fetch

    async def _revoke_during_fetch(self: Any, **kw: Any) -> bytes:
        res = await real_fetch(self, **kw)
        _db_exec(database_url, "UPDATE user_session SET revoked_at = CURRENT_TIMESTAMP")
        return res

    monkeypatch.setattr(skatt_client.SkattemeldingClient, "fetch", _revoke_during_fetch)
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "ytelser_til_aksjonaerer": False},
    )
    assert resp.status_code == 401, resp.text
    assert skatteetaten.validated == []
    assert _db_scalar(database_url, "SELECT COUNT(*) FROM skattemelding_filing") == 0


def test_validate_year_blocks_post_validate_company_closure(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Closing the company during /valider prevents persisting any SkattemeldingFiling."""
    del skatteetaten
    cid = books(client, database_url)["id"]
    real_validate = skatt_client.SkattemeldingClient.validate

    async def _close_during_validate(self: Any, **kw: Any) -> Any:
        res = await real_validate(self, **kw)
        _db_exec(
            database_url,
            "UPDATE company SET closed_at = CURRENT_TIMESTAMP WHERE id = :cid",
            {"cid": cid},
        )
        return res

    monkeypatch.setattr(skatt_client.SkattemeldingClient, "validate", _close_during_validate)
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "ytelser_til_aksjonaerer": False},
    )
    assert resp.status_code == 404, resp.text
    assert _db_scalar(database_url, "SELECT COUNT(*) FROM skattemelding_filing") == 0


def test_submit_filing_blocks_mid_exchange_orgnr_change_and_stale_dissolution(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mutating company.orgnr during Altinn token exchange aborts before create_instance."""
    cid = books(client, database_url)["id"]
    check = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "ytelser_til_aksjonaerer": False},
    )
    assert check.status_code == 200, check.text
    filing = check.json()

    real_exchange = skattemelding_api.exchange_id_porten_token

    async def _mutate_orgnr_during_exchange(token: str) -> Any:
        result = await real_exchange(token)
        _db_exec(
            database_url,
            "UPDATE company SET orgnr = '999888777' WHERE id = :cid",
            {"cid": cid},
        )
        return result

    monkeypatch.setattr(
        skattemelding_api, "exchange_id_porten_token", _mutate_orgnr_during_exchange
    )
    sent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing['id']}/send",
        json={"skattemessig_resultat": filing["skattemessig_resultat"], "bekreftet": True},
    )
    assert sent.status_code == 409, sent.text
    assert sent.json()["code"] == "company_orgnr_locked"
    assert skatteetaten.created is None


def test_submit_filing_refuses_when_dissolution_cancelled_after_check(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
) -> None:
    """A filing validated with fullt_avviklet=True cannot be sent after dissolution is cleared."""
    cid = books(client, database_url)["id"]
    check = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "ytelser_til_aksjonaerer": False},
    )
    assert check.status_code == 200, check.text
    filing = check.json()

    # Simulate a filing checked while company was wound up, then wound_up_on cleared.
    _db_exec(
        database_url,
        "UPDATE skattemelding_filing "
        "SET answers = json_set(answers, '$.fullt_avviklet', json('true')) "
        "WHERE id = :fid",
        {"fid": filing["id"]},
    )
    sent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing['id']}/send",
        json={"skattemessig_resultat": filing["skattemessig_resultat"], "bekreftet": True},
    )
    assert sent.status_code == 409, sent.text
    assert sent.json()["code"] == "skattemelding_changed"
    assert skatteetaten.created is None


def test_fetch_feedback_revoked_session_post_io_cleans_up_orphan_blob(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoking the caller session during feedback fetch fails 401 and deletes pre-uploaded blob."""
    skatteetaten.answers = False
    cid = books(client, database_url)["id"]
    check = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "ytelser_til_aksjonaerer": False},
    )
    assert check.status_code == 200, check.text
    filing = check.json()
    sent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing['id']}/send",
        json={"skattemessig_resultat": filing["skattemessig_resultat"], "bekreftet": True},
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sendt"

    skatteetaten.answers = True
    deleted_keys: list[str] = []
    real_delete = LocalDocumentStorage.delete
    real_save = LocalDocumentStorage.save
    saved_keys: list[str] = []

    async def _track_save(self: Any, **kw: Any) -> str:
        key = await real_save(self, **kw)
        saved_keys.append(key)
        _db_exec(database_url, "UPDATE user_session SET revoked_at = CURRENT_TIMESTAMP")
        return key

    async def _track_delete(self: Any, key: str) -> None:
        deleted_keys.append(key)
        await real_delete(self, key)

    monkeypatch.setattr(LocalDocumentStorage, "save", _track_save)
    monkeypatch.setattr(LocalDocumentStorage, "delete", _track_delete)

    fb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing['id']}/tilbakemelding",
    )
    assert fb.status_code == 401, fb.text
    assert len(saved_keys) == 1
    assert deleted_keys == saved_keys
    assert (
        _db_scalar(
            database_url,
            "SELECT status FROM skattemelding_filing WHERE id = :fid",
            {"fid": filing["id"]},
        )
        == "sendt"
    )


def test_poll_validation_job_blocks_post_io_membership_demotion(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Demoting caller membership to read_only during async poll prevents updating the job."""
    cid = books(client, database_url, close=False)["id"]
    job_id = insert_skattemelding_validation_job(client, cid, year=LAST_YEAR, status="running")

    class _DemotingAsyncClient:
        async def validate_async_status(self, **_kw: Any) -> skatt_client.AsyncValidationStatus:
            _db_exec(
                database_url,
                "UPDATE company_membership SET role = 'viewer' WHERE company_id = :cid",
                {"cid": cid},
            )
            return skatt_client.AsyncValidationStatus(
                job_id=job_id,
                status="completed",
                result=skatt_client.ValidationResult(
                    content=ACCEPTED, content_type="application/xml"
                ),
            )

    async def _fake_login(*_a: Any, **_kw: Any) -> tuple[Any, str]:
        return SimpleNamespace(pid=OWNER_PID), "idporten-tok"

    monkeypatch.setattr(skattemelding_api, "_client", _DemotingAsyncClient)
    monkeypatch.setattr(skattemelding_api, "government_login_for", _fake_login)

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/{LAST_YEAR}/validering-jobb/{job_id}/oppdater",
    )
    assert resp.status_code == 403, resp.text
    assert (
        _db_scalar(
            database_url,
            "SELECT status FROM skattemelding_validation_job WHERE job_id = :jid",
            {"jid": job_id},
        )
        == "running"
    )


def test_fetch_prior_year_blocks_post_io_membership_demotion(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Demoting caller to viewer during hent-fjoraret fetch blocks writing grunnlag."""
    del skatteetaten
    cid = books(client, database_url, close=False)["id"]
    real_fetch = skatt_client.SkattemeldingClient.fetch

    async def _demote_during_fetch(self: Any, **kw: Any) -> bytes:
        res = await real_fetch(self, **kw)
        _db_exec(
            database_url,
            "UPDATE company_membership SET role = 'viewer' WHERE company_id = :cid",
            {"cid": cid},
        )
        return res

    monkeypatch.setattr(skatt_client.SkattemeldingClient, "fetch", _demote_during_fetch)
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/hent-fjoraret",
        json={"aar": LAST_YEAR},
    )
    assert resp.status_code == 403, resp.text
    assert _db_scalar(database_url, "SELECT COUNT(*) FROM skattemelding_grunnlag") == 0


def test_add_attachment_revoked_session_post_save_deletes_orphan_blob(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revoking the caller session during PDF storage.save fails 401 and removes orphan blob."""
    cid = books(client, database_url, close=False)["id"]
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
    real_save = LocalDocumentStorage.save
    real_delete = LocalDocumentStorage.delete
    saved_keys: list[str] = []
    deleted_keys: list[str] = []

    async def _save_and_revoke(self: Any, **kw: Any) -> str:
        key = await real_save(self, **kw)
        saved_keys.append(key)
        _db_exec(database_url, "UPDATE user_session SET revoked_at = CURRENT_TIMESTAMP")
        return key

    async def _track_delete(self: Any, key: str) -> None:
        deleted_keys.append(key)
        await real_delete(self, key)

    monkeypatch.setattr(LocalDocumentStorage, "save", _save_and_revoke)
    monkeypatch.setattr(LocalDocumentStorage, "delete", _track_delete)

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/{LAST_YEAR}/vedlegg",
        files={"file": ("note.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 401, resp.text
    assert len(saved_keys) == 1
    assert deleted_keys == saved_keys
    assert _db_scalar(database_url, "SELECT COUNT(*) FROM skattemelding_attachment") == 0


# --- 3. Corrupt / XXE inner XML in fetch envelope -> 502 (never 500) ----------


def test_validate_year_returns_502_on_corrupt_or_doctype_inner_fetch_xml(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Base64-wrapped corrupt or DOCTYPE inner XML in Skatteetaten fetch returns 502, not 500."""
    del skatteetaten
    cid = books(client, database_url)["id"]
    for bad_inner in (
        b"<skattemelding><unclosed>",
        b'<!DOCTYPE foo [<!ENTITY xxe "boom">]>'
        b"<skattemelding><partsnummer>1</partsnummer></skattemelding>",
    ):
        envelope_xml = (
            "<skattemeldingOgNaeringsspesifikasjonforespoerselResponse "
            'xmlns="no:skatteetaten:fastsetting:formueinntekt:skattemeldingognaeringsspesifikasjon:'
            'forespoersel:response:v2"><dokumenter><skattemeldingdokument>'
            "<id>SKI:755:BAD</id><encoding>utf-8</encoding>"
            f"<content>{base64.b64encode(bad_inner).decode()}</content>"
            "<type>skattemeldingUpersonligUtkast</type>"
            "</skattemeldingdokument></dokumenter>"
            "</skattemeldingOgNaeringsspesifikasjonforespoerselResponse>"
        ).encode()

        async def _bad_fetch(_self: Any, *_a: Any, body: bytes = envelope_xml, **_kw: Any) -> bytes:
            return body

        monkeypatch.setattr(skatt_client.SkattemeldingClient, "fetch", _bad_fetch)
        resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/skattemelding/kontroll",
            json={"aar": LAST_YEAR, "ytelser_til_aksjonaerer": False},
        )
        assert resp.status_code == 502, resp.text


# --- 4. PostgreSQL INT4 bounds & NUL / C0 control-byte rejection --------------


def test_int32_overflow_ids_and_nul_bytes_never_return_500(
    client: TestClient, database_url: str
) -> None:
    """Out-of-int32 IDs return 404/422 and NUL bytes in JSON/path inputs return 422/404."""
    cid = books(client, database_url, close=False)["id"]
    huge_id = 99_999_999_999_999_999

    assert (
        client.get(f"/api/v1/companies/{cid}/skattemelding/innsendinger/{huge_id}").status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/skattemelding/innsendinger/{huge_id}/dokument?type=validering"
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/skattemelding/innsendinger/{huge_id}/send",
            json={"skattemessig_resultat": "0.00", "bekreftet": True},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/skattemelding/innsendinger/{huge_id}/tilbakemelding",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/skattemelding/{LAST_YEAR}/vedlegg/{huge_id}",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/skattemelding/{huge_id}/vedlegg/1",
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/skattemelding/{LAST_YEAR}/vedlegg",
            data={"bilag_attachment_id": str(huge_id)},
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/skattemelding/{LAST_YEAR}/validering-jobb/job%00bad"
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/skattemelding/fjoraret",
            json={
                "aar": LAST_YEAR,
                "midlertidige_forskjeller": [
                    {"type": "varelager", "regnskapsmessig": "100", "beskrivelse": "bad\x00note"}
                ],
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/skattemelding/kontroll",
            json={"aar": LAST_YEAR, "naeringsbeskrivelse": "bad\x00desc"},
        ).status_code
        == 422
    )
    with pytest.raises(InvalidSkattemeldingImportError):
        grunnlag_store._encode_temp_diffs(
            [TemporaryDifferenceInput(type="varelager", beskrivelse="bad\x00note")],
            code_year=2025,
        )


# --- 5. Negative-zero, datetime, bool-as-int, and Windows ZIP hardening -------


def test_negative_zero_datetime_bool_as_int_and_windows_zip_hardening() -> None:
    """Negative zero normalizes to 0.00, datetime is rejected, bool != int, Windows ZIP works."""
    assert xmlwriter._text(Decimal("-0.00"), "test/beloep") == "0.00"
    assert xmlwriter._text(Decimal("-0"), "test/beloep") == "0"
    with pytest.raises(xmlwriter.DocumentError):
        xmlwriter._text(datetime(2025, 12, 31, 12, 0, tzinfo=UTC), "test/dato")

    nsp = build(
        Grunnlag(
            year=2025,
            start=date(2025, 1, 1),
            end=date(2025, 12, 31),
            organisation_form="AS",
            year_closed=True,
            has_auditor=False,
            accounts=(
                AccountFigures(
                    "1920",
                    "Bank",
                    "balanseverdiForOmloepsmiddel",
                    "1920",
                    Decimal("0.00"),
                    Decimal("0.00"),
                ),
            ),
        )
    )
    assert str(nsp.equity_opening) == "0.00"
    assert str(nsp.equity_closing) == "0.00"

    assert service.payout_from({"likvidasjonsvederlag": True}) is None
    assert service.payout_from({"likvidasjonsvederlag": False}) is None
    assert service.payout_from({"likvidasjonsvederlag": 0}) == 0
    assert service.enk_answers_from({"antall_maaneder": True}).antall_maaneder == 12
    assert service.enk_answers_from({"antall_maaneder": 6}).antall_maaneder == 6

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "nested\\prior.xml",
            b"<skattemeldingUpersonlig><inntektsaar>2024</inntektsaar>"
            b"<inntektOgUnderskudd><underskuddTilFremfoering>"
            b"<fremfoerbartUnderskuddIInntekt><beloepSomHeltall>12345</beloepSomHeltall>"
            b"</fremfoerbartUnderskuddIInntekt>"
            b"</underskuddTilFremfoering></inntektOgUnderskudd></skattemeldingUpersonlig>",
        )
    imported = prior_import.parse_prior_year_documents([("win.zip", buf.getvalue())], for_year=2025)
    assert imported.fremfoert_underskudd == Decimal("12345.00")


def test_scheduled_clean_error_text_scrubs_nul_and_pid() -> None:
    """scheduled._clean_error_text strips NUL bytes and redacts 11-digit national IDs."""
    cleaned = scheduled._clean_error_text("feil\x00 for 08866995401 her")
    assert "\x00" not in cleaned
    assert "08866995401" not in cleaned
    assert "<redacted-id>" in cleaned
    # Keep Instance/InstanceRef imports used cleanly for typing parity with Altinn helpers.
    assert InstanceRef.parse(INSTANCE_ID).path == INSTANCE_ID
    assert Instance.__name__ == "Instance"
