"""Pass 1 deep-audit regression tests for ``be-skattemelding``.

Covers security, XML/envelope safety, Decimal/int bounds, PostgreSQL
``FOR NO KEY UPDATE`` locking, and state-machine/error-handling hardening
across ``myntos.skattemelding`` and ``myntos.api.v1.skattemelding``.
"""

from __future__ import annotations

import base64
import inspect
import io
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from fastapi.testclient import TestClient
from lxml import etree
from pydantic import ValidationError

from myntos.api.v1 import skattemelding as skattemelding_api
from myntos.api.v1.skattemelding import (
    attachments as skatt_attachments,
)
from myntos.api.v1.skattemelding import (
    helpers as skatt_helpers,
)
from myntos.api.v1.skattemelding import (
    submission as skatt_submission,
)
from myntos.api.v1.skattemelding import (
    validation as skatt_validation,
)
from myntos.api.v1.skattemelding.schemas import (
    SavePriorValuesPayload,
    SubmissionPayload,
    TemporaryDifferencePayload,
    ValidationPayload,
)
from myntos.integrations.altinn.instances import Instance, InstanceRef
from myntos.integrations.skatteetaten import client as skatt_client
from myntos.skattemelding import (
    envelope,
    filings_store,
    grunnlag_store,
    personlig,
    prior_import,
    scheduled,
    schema,
    upersonlig,
    xmlwriter,
)
from myntos.skattemelding.errors import InvalidSkattemeldingImportError
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus
from myntos.skattemelding.naeringsspesifikasjon import (
    AccountFigures,
    Grunnlag,
    Naeringsspesifikasjon,
    Post,
    Regnskapsplikt,
    TemporaryDifferenceInput,
    Virksomhetstype,
    build,
)
from myntos.skattemelding.naeringsspesifikasjon.builder import _rate
from myntos.storage.base import StorageError
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import insert_skattemelding_validation_job, write
from tests.test_skattemelding_api import LAST_YEAR, Skatteetaten, books
from tests.test_skattemelding_api import skatteetaten as skatteetaten

_XSD_DIR = Path(__file__).resolve().parents[1] / "src" / "myntos" / "skattemelding" / "xsd"
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True)


# --- 1. Huge-exponent / unbounded Decimal & int hardening ---------------------


def test_xmlwriter_rejects_huge_exponent_decimal_and_huge_int() -> None:
    """xmlwriter._text refuses huge-exponent Decimals and huge ints with DocumentError."""
    req_schema = schema.load(schema.REQUEST)
    for bad in (
        Decimal("1E+1000000"),
        Decimal("50E-1000000"),
        Decimal("0E-1000000"),
        Decimal("NaN"),
        Decimal("Infinity"),
    ):
        with pytest.raises(xmlwriter.DocumentError):
            xmlwriter._text(bad, "test/beloep")
    with pytest.raises(xmlwriter.DocumentError):
        xmlwriter._text(10**30, "test/heltall")
    assert xmlwriter._text(Decimal("0.00"), "test/beloep") == "0.00"
    assert xmlwriter._text(Decimal("12.3456789012"), "test/prosent") == "12.3456789012"
    assert req_schema.root == "skattemeldingOgNaeringsspesifikasjonRequest"


def test_schemas_reject_huge_exponent_decimals_and_unbounded_ints() -> None:
    """Pydantic request schemas reject huge-exponent Decimals and oversized ints."""
    with pytest.raises(ValidationError):
        SavePriorValuesPayload(aar=2025, fremfoert_underskudd=Decimal("1e50"))
    with pytest.raises(ValidationError):
        SavePriorValuesPayload(aar=2025, inngaaende_egenkapital_overstyring=Decimal("1e50"))
    with pytest.raises(ValidationError):
        TemporaryDifferencePayload(type="varelager", regnskapsmessig=Decimal("1e50"))
    with pytest.raises(ValidationError):
        ValidationPayload(aar=2025, andel_innehaver=Decimal("50E-1000000"))
    with pytest.raises(ValidationError):
        ValidationPayload(aar=2025, likvidasjonsvederlag=10**30)
    with pytest.raises(ValidationError):
        SubmissionPayload(skattemessig_resultat=Decimal("1e50"), bekreftet=True)

    ok_val = ValidationPayload(aar=2025, andel_innehaver=Decimal("33.3333333333"))
    assert ok_val.andel_innehaver == Decimal("33.3333333333")


def test_save_prior_values_api_returns_422_on_huge_decimal(
    client: TestClient, database_url: str
) -> None:
    """PUT .../skattemelding/fjoraret returns 422 instead of 500 on huge-exponent Decimal."""
    cid = books(client, database_url, close=False)["id"]

    resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/skattemelding/fjoraret",
        json={"aar": LAST_YEAR, "fremfoert_underskudd": "1e50"},
    )
    assert resp.status_code == 422


def test_grunnlag_store_encode_temp_diffs_rejects_huge_decimal() -> None:
    """Direct grunnlag_store._encode_temp_diffs calls raise InvalidSkattemeldingImportError."""
    with pytest.raises(InvalidSkattemeldingImportError):
        grunnlag_store._encode_temp_diffs(
            [
                TemporaryDifferenceInput(
                    type="varelager",
                    regnskapsmessig=Decimal("1e50"),
                )
            ],
            code_year=2025,
        )


# --- 2. XML / Envelope / Prior-import hardening -------------------------------


def test_envelope_strict_base64_partsnummer_and_namespace_checks() -> None:
    """envelope rejects corrupt base64, invalid/overflow partsnummer, and unnamespaced XML."""
    bad_b64_fetch = (
        b"<skattemeldingOgNaeringsspesifikasjonforespoerselResponse>"
        b"<dokumenter><skattemeldingdokument>"
        b"<id>SKI:1</id><type>skattemeldingUpersonligUtkast</type>"
        b"<content>not!valid!base64!!!</content>"
        b"</skattemeldingdokument></dokumenter>"
        b"</skattemeldingOgNaeringsspesifikasjonforespoerselResponse>"
    )
    with pytest.raises(envelope.EnvelopeError, match="base64"):
        envelope.parse_fetch(bad_b64_fetch)

    inner_xml = (
        b'<skattemelding xmlns="urn:test"><partsnummer>3001570199</partsnummer></skattemelding>'
    )
    wrapped_b64 = base64.b64encode(inner_xml).decode("ascii")
    spaced_b64 = f"  {wrapped_b64[:12]}\n  {wrapped_b64[12:]}  "
    good_fetch = (
        b"<skattemeldingOgNaeringsspesifikasjonforespoerselResponse>"
        b"<dokumenter><skattemeldingdokument>"
        b"<id>SKI:1</id><type>skattemeldingUpersonligUtkast</type>"
        b"<content>" + spaced_b64.encode("ascii") + b"</content>"
        b"</skattemeldingdokument></dokumenter>"
        b"</skattemeldingOgNaeringsspesifikasjonforespoerselResponse>"
    )
    parsed = envelope.parse_fetch(good_fetch)
    assert parsed.partsnummer == 3001570199

    for raw_pn in ("-1", "0", "١٢٣٤٥", str(1 << 64)):
        xml_str = (
            f'<skattemelding xmlns="urn:test"><partsnummer>{raw_pn}</partsnummer></skattemelding>'
        )
        melding = envelope.FetchedMelding(
            id="SKI:1",
            type="skattemeldingUpersonligUtkast",
            content=xml_str.encode(),
        )
        assert melding.partsnummer is None

    unnamespaced = envelope.FetchedMelding(
        id="SKI:1",
        type="skattemeldingUpersonligUtkast",
        content=b"<skattemelding><partsnummer>123</partsnummer></skattemelding>",
    )
    with pytest.raises(envelope.EnvelopeError, match="navnerom"):
        envelope.request_xml(
            year=2025,
            melding=unnamespaced,
            naeringsspesifikasjon=b'<naeringsspesifikasjon xmlns="urn:test"/>',
            innsendingstype=envelope.Innsendingstype.KOMPLETT,
            forhaandsfastsetting=True,
        )


def test_prior_import_handles_non_ascii_year_digits_and_oversized_zip(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Non-ASCII superscript digit in <inntektsaar> never crashes with ValueError 500."""
    xml_doc = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b"<skattemeldingUpersonlig>"
        b"<inntektsaar>\xc2\xb2</inntektsaar>"
        b"<inntektOgUnderskudd><underskuddTilFremfoering>"
        b"<fremfoerbartUnderskuddIInntekt><beloepSomHeltall>10000</beloepSomHeltall>"
        b"</fremfoerbartUnderskuddIInntekt>"
        b"</underskuddTilFremfoering></inntektOgUnderskudd>"
        b"</skattemeldingUpersonlig>"
    )
    imported = prior_import.parse_prior_year_documents(
        [("prior.xml", xml_doc)], for_year=2025, source="xml_upload"
    )
    assert imported.source_year is None
    assert imported.fremfoert_underskudd == Decimal("10000.00")

    cid = books(client, database_url, close=False)["id"]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr(
            "doc.xml",
            b"<skattemeldingUpersonlig>" + b"a" * 2048 + b"</skattemeldingUpersonlig>",
        )
    zip_bytes = buf.getvalue()

    monkeypatch.setattr(prior_import, "_MAX_UNPACKED_BYTES", 512)
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/importer-fjoraret",
        data={"aar": str(LAST_YEAR)},
        files=[("files", ("prior.zip", zip_bytes, "application/zip"))],
    )
    assert resp.status_code == 422
    assert "maksgrensen" in resp.json()["detail"].lower()


# --- 3. Decimal clean serialization, upersonlig, and personlig ----------------


def test_builder_rate_avoids_scientific_notation() -> None:
    """_rate() never emits scientific notation like '2E+1' in JSON responses."""
    for part, whole, expected in (
        (Decimal("2000"), Decimal("10000"), "20"),
        (Decimal("10000"), Decimal("10000"), "100"),
        (Decimal("0"), Decimal("10000"), "0"),
        (Decimal("1550"), Decimal("10000"), "15.5"),
    ):
        rendered = str(_rate(part, whole))
        assert rendered == expected
        assert "E" not in rendered and "e" not in rendered


def test_upersonlig_skips_sub_half_krone_loss_carryforward() -> None:
    """Sub-50-øre fremfoert_underskudd rounding to 0 kr does not emit an empty loss block."""
    grunnlag = Grunnlag(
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
                Decimal("100"),
                Decimal("100"),
            ),
            AccountFigures("2000", "EK", "egenkapital", "2000", Decimal("-100"), Decimal("-100")),
        ),
    )
    nsp = build(grunnlag)
    sections, _ = upersonlig.additions(
        nsp,
        upersonlig.Answers(benefits_with_shareholders=False),
        fremfoert_underskudd=Decimal("0.40"),
    )
    assert "inntektOgUnderskudd" not in sections


def test_personlig_complete_uses_merge_nested_and_formue_skips_unknown_post() -> None:
    """personlig.complete inserts jordbruksfradrag into existing <naering> validly against XSD."""
    ns = schema.skattemelding_personlig(2025).namespace
    fetched = envelope.FetchedMelding(
        id="SKI:2025",
        type="skattemeldingPersonligUtkast",
        content=(
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<skattemelding xmlns="{ns}">'
            f"<partsreferanse>1234567890</partsreferanse>"
            f"<inntektsaar>2025</inntektsaar>"
            f"<naering><oppgavegiver><id>opp-1</id>"
            f"<oppgavegiversNavn><organisasjonsnavn>Tine SA</organisasjonsnavn></oppgavegiversNavn>"
            f"</oppgavegiver>"
            f"<annetFradragKnyttetTilNaeringsvirksomhet><id>af-1</id>"
            f"</annetFradragKnyttetTilNaeringsvirksomhet>"
            f"</naering>"
            f"</skattemelding>"
        ).encode(),
    )
    nsp = Naeringsspesifikasjon(
        year=2025,
        start=date(2025, 1, 1),
        end=date(2025, 12, 31),
        regnskapsplikt=Regnskapsplikt.INGEN,
        business_type=Virksomhetstype.ENKELTPERSONFORETAK,
        rules=None,
        has_auditor=False,
        posts=(
            Post(
                category="balanseverdiForOmloepsmiddel",
                code="9999",
                name="Ukjent",
                amount=Decimal("100.00"),
                subtracted=False,
                natural=Decimal("100.00"),
                accounts=("1999",),
            ),
        ),
        saldi=(),
        gain_loss=None,
        permanent=(),
        equity_opening=Decimal("0.00"),
        equity_changes=(),
        equity_closing=Decimal("0.00"),
        result=Decimal("0.00"),
        additions=Decimal("0.00"),
        deductions=Decimal("0.00"),
        temporary_change=Decimal("0.00"),
        taxable_result=Decimal("0.00"),
    )
    f_val, _ = personlig.formue(nsp)
    assert f_val.with_discount == 0 and f_val.without_discount == 0 and f_val.debt == 0

    completed, _ = personlig.complete(
        fetched,
        nsp,
        jordbruksfradrag=personlig.JordbruksfradragXmlInput(
            vilkaar_oppfylt=True, kommunenummer="0301"
        ),
    )
    assert b"<jordbruksfradrag>" in completed
    assert b"0301" in completed
    xsd_doc = etree.XMLSchema(etree.parse(str(_XSD_DIR / "skattemelding_v13_ekstern.xsd"), _PARSER))
    xsd_doc.assertValid(etree.fromstring(completed, _PARSER))


# --- 4. FOR NO KEY UPDATE locking & state-machine / error hardening -----------


def test_all_skattemelding_locks_use_for_no_key_update() -> None:
    """Every row lock in skattemelding and api/v1/skattemelding uses key_share=True."""
    for fn in (
        skatt_submission.submit_filing,
        skatt_submission.fetch_feedback,
        skatt_validation.poll_validation_job,
        skatt_attachments.add_skattemelding_attachment,
        skatt_attachments.delete_skattemelding_attachment,
        grunnlag_store.upsert_grunnlag,
        grunnlag_store.apply_prior_year_import,
        filings_store.get_attachment,
        filings_store.get_validation_job,
        filings_store.get_filing,
        scheduled._poll_existing_job,
        scheduled._process_company,
    ):
        src = inspect.getsource(fn)
        assert "key_share=True" in src, f"{fn.__module__}.{fn.__qualname__} missing key_share=True"
        assert ".with_for_update()" not in src, (
            f"{fn.__module__}.{fn.__qualname__} still uses bare .with_for_update()"
        )


@pytest.mark.asyncio
async def test_record_answer_document_never_downgrades_mottatt() -> None:
    """An empty/revisor-waiting answer never downgrades a filing already marked MOTTATT."""

    class _NoopDb:
        async def flush(self) -> None:
            return None

    filing = SkattemeldingFiling(
        id=1,
        company_id=1,
        year=2025,
        status=SkattemeldingStatus.MOTTATT.value,
        melding_id="SKI:1",
        partsnummer=3001570199,
        request_xml="<req/>",
        content_hash="abc",
        answers={},
        has_auditor=True,
        aarsresultat=Decimal("0.00"),
        skattemessig_resultat=Decimal("0.00"),
        beregnet_skatt=Decimal("1000.00"),
        findings=[],
        validation_status="validertOK",
        validation_xml="<val/>",
        outcome="Mottatt",
        outcome_text="Din skattemelding er mottatt",
        feedback_received_at=datetime.now(UTC),
        documents=[],
    )
    stale_answer = skatt_client.SkattemeldingAnswer(
        instance=Instance(
            ref=InstanceRef(
                party_id=50001337,
                instance_guid="1d6c3f0e-7b2a-4c55-9a8e-0f4b6c2d9e71",
            ),
            current_task=skatt_client.REVISOR_TASK,
            process_ended=False,
            data=(),
            raw={"status": {"substatus": {"label": "Venter", "description": "Stale"}}},
        ),
        element=None,
        content=None,
    )
    orphans = await skatt_helpers.record_answer_document(
        _NoopDb(),  # type: ignore[arg-type]
        filing,
        stale_answer,
        None,
    )
    assert orphans == []
    assert filing.status == SkattemeldingStatus.MOTTATT.value
    assert filing.outcome == "Mottatt"


def test_helpers_pid_redaction_validation_and_viewer_url_encoding() -> None:
    """PID scrubbing catches underscore-adjacent IDs, rejects non-ASCII, and encodes viewer URL."""
    assert "<redacted-id>" in skatt_helpers._redact_text("err_08866995401_end")
    assert "08866995401" not in skatt_helpers._redact_text("err_08866995401_end")

    with pytest.raises(HTTPException) as exc_info:
        skatt_helpers._require_pid(SimpleNamespace(pid="٠٨٨٦٦٩٩٥٤٠١"))  # type: ignore[arg-type]
    assert exc_info.value.status_code == 409

    url = skatt_helpers._viewer_url("50001337/guid&evil=1")
    assert url is not None
    assert "%26evil%3D1" in url


def test_poll_validation_job_completed_without_result_returns_502_not_corrupt_completed(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST .../validering-jobb/{id}/oppdater returns 502 if completed without XML result."""
    cid = books(client, database_url, close=False)["id"]
    job_id = insert_skattemelding_validation_job(client, cid, year=LAST_YEAR, status="running")

    class _BrokenAsyncClient:
        async def validate_async_status(self, **_kw: Any) -> skatt_client.AsyncValidationStatus:
            return skatt_client.AsyncValidationStatus(
                job_id=job_id, status="completed", result=None
            )

    async def _fake_login(*_a: Any, **_kw: Any) -> tuple[Any, str]:
        return SimpleNamespace(pid="08866995401"), "idporten-tok"

    monkeypatch.setattr(skattemelding_api, "_client", _BrokenAsyncClient)
    monkeypatch.setattr(skattemelding_api, "government_login_for", _fake_login)

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/{LAST_YEAR}/validering-jobb/{job_id}/oppdater",
    )
    assert resp.status_code == 502

    get_resp = client.get(
        f"/api/v1/companies/{cid}/skattemelding/{LAST_YEAR}/validering-jobb/{job_id}"
    )
    assert get_resp.status_code == 200
    assert get_resp.json()["status"] == "running"
    assert get_resp.json()["filing"] is None


def test_submit_filing_storage_error_on_attachment_returns_502_with_filing(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """StorageError loading an attachment after create_instance records FEILET and returns 502."""
    cid = books(client, database_url)["id"]

    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
    att_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/{LAST_YEAR}/vedlegg",
        files={"file": ("note.pdf", pdf_bytes, "application/pdf")},
    )
    assert att_resp.status_code == 201, att_resp.text

    check = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "ytelser_til_aksjonaerer": False},
    )
    assert check.status_code == 200, check.text
    filing = check.json()

    async def _boom_load(self: Any, key: str) -> bytes:
        raise StorageError("simulated R2 outage")

    monkeypatch.setattr(LocalDocumentStorage, "load", _boom_load)

    sent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing['id']}/send",
        json={
            "skattemessig_resultat": filing["skattemessig_resultat"],
            "bekreftet": True,
        },
    )
    assert sent.status_code == 502, sent.text
    body = sent.json()
    assert body["code"] == "submission_failed"
    assert body["filing"]["status"] == "feilet"
    assert body["filing"]["altinn_instance_id"] is not None
    assert len(skatteetaten.uploads) == 1


def test_filed_document_unreadable_request_xml_does_not_break_validering_and_returns_502(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
) -> None:
    """Corrupt request_xml still allows validering download and returns 502 on nsp download."""
    del skatteetaten
    cid = books(client, database_url)["id"]

    check = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "ytelser_til_aksjonaerer": False},
    )
    assert check.status_code == 200, check.text
    filing_id = check.json()["id"]

    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE skattemelding_filing SET request_xml = :bad WHERE id = :fid"),
            {"bad": "<not-valid-xml", "fid": filing_id},
        )
    engine.dispose()

    val_resp = client.get(
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing_id}/dokument?type=validering"
    )
    assert val_resp.status_code == 200

    nsp_resp = client.get(
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing_id}/dokument"
        "?type=naeringsspesifikasjon"
    )
    assert nsp_resp.status_code == 502
