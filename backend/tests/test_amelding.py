"""Comprehensive tests for A-melding (A02/A03/A07) and annual Sammenstillingsoppgave.

Covers:
- Preview with blocking missing-underenhet finding, negative forskuddstrekk per Skatteetaten
  schema, 0-kr active employment reporting, and strictly masked fnr in JSON.
- Canonical A02 XML generation (namespace, opplysningspliktig, virksomhet, negative
  forskuddstrekk, AGA zones) and strict refusal (403 not_for_agent_keys) for agent keys.
- Direct Skatteetaten submission via Maskinporten systembruker (idempotencyKey header, key_send
  202 approval hold for agent keys, replacement submission flag on re-submit).
- A03 feedback polling (updates status to godkjent, stores 76940524802, KIDs, due dates).
- A07 reconciliation against LONN ledger accounts 5000, 2600, and 2770 (both balanced 0.00 kr
  diff and 0.01 kr / 1 øre discrepancy detection).
- Annual Sammenstillingsoppgave list & pure-Python PDF (skatteforvaltningsloven § 7-12,
  unencrypted, zero fnr printed).
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from lxml import etree as lxml_etree
from pypdf import PdfReader

from myntos.amelding import builder as amelding_builder
from myntos.amelding import service as amelding_service
from myntos.amelding import xmlwriter
from myntos.amelding.xmlwriter import AMELDING_NAMESPACE
from myntos.core.config import Settings, get_settings
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from tests.conftest import agent_header, insert_system_user, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company

AMELDING_XSD = Path(__file__).parent / "fixtures" / "amelding" / "a-meldingen_v2_3.xsd"
_AMELDING_SCHEMA = lxml_etree.XMLSchema(lxml_etree.parse(str(AMELDING_XSD)))


def _assert_valid_a02_xsd(xml_bytes: bytes, tmp_path: Path | None = None) -> None:
    """Validate A02 XML against Skatteetaten's official a-meldingen_v2_3.xsd."""
    doc = lxml_etree.fromstring(xml_bytes)
    _AMELDING_SCHEMA.assertValid(doc)
    if tmp_path is not None and shutil.which("xmllint") is not None:
        target = tmp_path / "a02.xml"
        target.write_bytes(xml_bytes)
        res = subprocess.run(  # noqa: S603
            ["xmllint", "--noout", "--schema", str(AMELDING_XSD), str(target)],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr


TENOR_FNR_1 = "26829398612"
TENOR_FNR_2 = "08866995401"


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


class _StubTokenProvider:
    async def get_access_token(
        self,
        scopes: Any,
        *,
        consumer_org: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> str:
        del scopes, consumer_org, systemuser_org, external_ref
        return "stub-amelding-token"


def _seed_employer_with_posted_run(client: TestClient) -> tuple[int, int]:
    """Create AS with underenhet, two employees (one paid, one 0-kr active), and posted March."""
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000012", name="Melding AS")
    cid = int(company["id"])

    # Employee 1: 50 000 kr monthly salary, 30 % prosentkort -> 15 000 kr forskuddstrekk.
    e1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Kari Fastlønn", "fnr": TENOR_FNR_1, "employee_number": "1"},
    ).json()
    e1_id = int(e1["id"])
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{e1_id}/skattekort",
            json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "30.00"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{e1_id}/arbeidsforhold",
            json={
                "start_date": f"{THIS_YEAR}-01-01",
                "monthly_salary": "50000.00",
                "occupation_code": "1120105",
            },
        ).status_code
        == 201
    )

    # Employee 2: active employment with 0 kr monthly salary (must still appear in A-melding!).
    e2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Per Nullønn", "fnr": TENOR_FNR_2, "employee_number": "2"},
    ).json()
    e2_id = int(e2["id"])
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{e2_id}/arbeidsforhold",
            json={
                "start_date": f"{THIS_YEAR}-01-01",
                "monthly_salary": "0.00",
                "occupation_code": "1120105",
            },
        ).status_code
        == 201
    )

    # Post March payroll run (50 000 gross, 15 000 tax, 1 000 OTP, 7 191 AGA).
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 3, "payday": f"{THIS_YEAR}-03-25"},
    )
    assert draft.status_code == 201, draft.text
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{draft.json()['id']}/bokfor",
    )
    assert posted.status_code == 200, posted.text
    return cid, e1_id


def test_amelding_preview_a02_xml_and_agent_key_boundary(
    client: TestClient, payroll_pii_key: str, tmp_path: Path
) -> None:
    del payroll_pii_key
    cid, _ = _seed_employer_with_posted_run(client)

    # Without underenhet_orgnr: preview flags blocking finding and XML download refuses 409.
    prev_missing = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert prev_missing.status_code == 200, prev_missing.text
    assert prev_missing.json()["submittable"] is False
    assert any(
        f["code"] == "mangler_underenhet_orgnr" and f["blocking"]
        for f in prev_missing.json()["findings"]
    )
    xml_blocked = client.get(
        f"/api/v1/companies/{cid}/amelding/xml",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert xml_blocked.status_code == 409
    assert xml_blocked.json()["code"] == "amelding_not_ready"

    # Set underenhet_orgnr.
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={
                "underenhet_orgnr": "910000047",
                "aga_zone": "1",
                "aga_beregningsregel": "generelleNaeringer",
                "default_feriepenger_rate": "0.1200",
                "otp_rate": "0.0200",
                "default_payday_day": 25,
            },
        ).status_code
        == 200
    )

    # Preview succeeds: masked fnr only, BOTH active employees present, negative forskuddstrekk!
    prev = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert prev.status_code == 200, prev.text
    assert TENOR_FNR_1 not in prev.text
    assert TENOR_FNR_2 not in prev.text
    body = prev.json()
    assert body["submittable"] is True
    assert len(body["inntektsmottakere"]) == 2
    kari = next(r for r in body["inntektsmottakere"] if r["full_name"] == "Kari Fastlønn")
    assert kari["forskuddstrekk"] == "-15000.00"
    assert kari["fnr_masked"] == "268293 *****"
    per = next(r for r in body["inntektsmottakere"] if r["full_name"] == "Per Nullønn")
    assert per["gross_total"] == "0.00"
    assert len(per["arbeidsforhold"]) == 1

    # Raw A02 XML download works for human with ledger:write and validates against
    # Skatteetaten's official a-meldingen_v2_3.xsd (lxml + xmllint).
    xml_resp = client.get(
        f"/api/v1/companies/{cid}/amelding/xml",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert xml_resp.status_code == 200, xml_resp.text
    _assert_valid_a02_xsd(xml_resp.content, tmp_path)

    root = ET.fromstring(xml_resp.content)  # noqa: S314
    ns = {"a": AMELDING_NAMESPACE}
    assert AMELDING_NAMESPACE == "urn:ske:fastsetting:innsamling:a-meldingen:v2_3"
    assert root.find("a:Leveranse/a:leveringstidspunkt", namespaces=ns) is not None
    assert root.findtext("a:Leveranse/a:kalendermaaned", namespaces=ns) == f"{THIS_YEAR}-03"
    assert root.findtext("a:Leveranse/a:meldingsId", namespaces=ns) == (
        f"myntos-910000012-{THIS_YEAR}-03-utkast"
    )
    assert root.findtext(
        "a:Leveranse/a:opplysningspliktig/a:norskIdentifikator", namespaces=ns
    ) == ("910000012")
    assert (
        root.findtext("a:Leveranse/a:oppgave/a:virksomhet/a:norskIdentifikator", namespaces=ns)
        == "910000047"
    )
    # 2026+ betalingsinformasjon carries sumArbeidsgiveravgift and per-payday forskuddstrekk.
    assert (
        root.findtext(
            "a:Leveranse/a:oppgave/a:betalingsinformasjon/a:sumArbeidsgiveravgift",
            namespaces=ns,
        )
        == "7191"
    )
    assert (
        root.find(
            "a:Leveranse/a:oppgave/a:betalingsinformasjon/a:sumForskuddstrekk",
            namespaces=ns,
        )
        is None
    )
    payday_rows = root.findall(
        "a:Leveranse/a:oppgave/a:betalingsinformasjon/a:sumForskuddstrekkPerLoennsutbetalingsdato",
        namespaces=ns,
    )
    assert [
        (
            r.findtext("a:loennsutbetalingsdato", namespaces=ns),
            r.findtext("a:beloep", namespaces=ns),
        )
        for r in payday_rows
    ] == [(f"{THIS_YEAR}-03-25", "15000")]

    # Negative whole-kroner forskuddstrekk in A02 XML (BeloepSomHeltall)!
    tax_values = [
        el.text
        for el in root.findall(".//a:forskuddstrekk/a:beloep", namespaces=ns)
        if el.text is not None
    ]
    assert tax_values == ["-15000"]

    # AGA lives inside <virksomhet><arbeidsgiveravgift> split into wage + OTP bases.
    wage_aga = root.find(
        "a:Leveranse/a:oppgave/a:virksomhet/a:arbeidsgiveravgift/a:loennOgGodtgjoerelse",
        namespaces=ns,
    )
    assert wage_aga is not None
    assert wage_aga.findtext("a:beregningskodeForArbeidsgiveravgift", namespaces=ns) == (
        "generelleNaeringer"
    )
    assert wage_aga.findtext("a:avgiftsgrunnlagBeloep", namespaces=ns) == "50000.00"
    otp_aga = root.find(
        "a:Leveranse/a:oppgave/a:virksomhet/a:arbeidsgiveravgift/a:tilskuddOgPremieTilPensjon",
        namespaces=ns,
    )
    assert otp_aga is not None
    assert otp_aga.findtext("a:avgiftsgrunnlagBeloep", namespaces=ns) == "1000.00"

    # Our own A07/A02 XML parser round-trips v2.3 A02 XML cleanly.
    parsed_roundtrip = ske_amelding.parse_a07_xml(xml_resp.content)
    assert parsed_roundtrip.opplysningspliktig_orgnr == "910000012"
    assert parsed_roundtrip.virksomhet_orgnr == "910000047"
    assert parsed_roundtrip.sum_gross == Decimal("50000.00")
    assert parsed_roundtrip.sum_forskuddstrekk == Decimal("15000.00")
    assert parsed_roundtrip.sum_aga_basis == Decimal("51000.00")
    assert parsed_roundtrip.sum_aga == Decimal("7191.00")

    # Raw A02 XML MUST be closed to agent keys (contains plaintext fnr!).
    key_hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    key_xml = client.get(
        f"/api/v1/companies/{cid}/amelding/xml",
        params={"year": THIS_YEAR, "month": 3},
        headers=key_hdr,
    )
    assert key_xml.status_code == 403
    assert key_xml.json()["code"] == "not_for_agent_keys"


def test_amelding_submit_a03_replacement_a07_reconciliation_and_sammenstilling_pdf(
    client: TestClient, payroll_pii_key: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    del payroll_pii_key
    cid, e1_id = _seed_employer_with_posted_run(client)
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={
                "underenhet_orgnr": "910000047",
                "aga_zone": "1",
                "aga_beregningsregel": "generelleNaeringer",
                "default_feriepenger_rate": "0.1200",
                "otp_rate": "0.0200",
                "default_payday_day": 25,
            },
        ).status_code
        == 200
    )

    insert_system_user(
        client,
        cid,
        resources=(
            systemregister.AMELDING_RESOURCE,
            systemregister.AMELDING_AVSTEMMING_RESOURCE,
        ),
    )
    monkeypatch.setenv("SKATTEETATEN_AMELDING_API_BASE_URL", "https://amelding.test")
    get_settings.cache_clear()
    monkeypatch.setattr(amelding_service, "is_amelding_available", lambda _cfg=None: True)
    monkeypatch.setattr(amelding_service, "get_token_provider", _StubTokenProvider)

    sent_payloads: list[tuple[str, str, bytes]] = []
    a07_state: dict[str, Any] = {
        "forskuddstrekk": "-15000",
        "gross": "50000.00",
        "aga": "7191",
        "polls": 0,
    }
    a07_order_id = "019a1111-2222-7333-8444-555555555555"

    def amelding_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and "/innsending/" in request.url.path:
            idem = request.headers.get("idempotencyKey", "")
            assert idem, "missing idempotencyKey header"
            assert request.headers.get("content-type") == "application/json"
            assert request.headers.get("accept") == "application/json"
            sent_payloads.append((request.url.path, idem, request.content))
            return httpx.Response(
                200,
                json={
                    "forsendelseId": f"fors-{len(sent_payloads)}",
                    "dialogId": "dlg-001",
                    "meldingsId": idem,
                },
            )
        if request.method == "GET" and "/forsendelser/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "status": "GODKJENT",
                    "statuskode": "A03-OK",
                    "meldinger": [],
                    "betalingsinformasjon": {
                        "kontonummer": "76940524802",
                        "forskuddstrekkKid": "1234567890123",
                        "forskuddstrekkForfall": f"{THIS_YEAR}-03-26",
                        "agaKid": "9876543210987",
                        "agaForfall": f"{THIS_YEAR}-05-15",
                    },
                },
            )
        if request.method == "POST" and request.url.path.endswith("/bestillinger"):
            body = json.loads(request.content)
            assert body == {
                "opplysningspliktig": "910000012",
                "oensketInntektsaar": THIS_YEAR,
                "oensketPeriodeFra": 1,
                "oensketPeriodeTil": 12,
                "utenInntektsmottakere": True,
            }
            a07_state["polls"] = 0
            return httpx.Response(201, json={"id": a07_order_id, "status": "OPPRETTES"})
        if request.method == "GET" and request.url.path.endswith(f"/bestillinger/{a07_order_id}"):
            a07_state["polls"] += 1
            return httpx.Response(200, json={"id": a07_order_id, "status": "KLAR"})
        if request.method == "GET" and request.url.path.endswith(f"/rapporter/{a07_order_id}"):
            return httpx.Response(
                200,
                json={
                    "mottatt": {
                        "avstemmingstidspunkt": f"{THIS_YEAR}-04-01T10:00:00Z",
                        "fomKalendermaaned": f"{THIS_YEAR}-01",
                        "tomKalendermaaned": f"{THIS_YEAR}-12",
                        "opplysningspliktig": {
                            "norskIdentifikator": "910000012",
                            "navn": "Melding AS",
                            "innsendinger": [
                                {
                                    "innsender": "910000012",
                                    "kalendermaaned": f"{THIS_YEAR}-03",
                                    "meldingsId": "m-1",
                                    "status": "GODKJENT",
                                    "mottattAvgiftOgTrekkTotalt": {
                                        "sumForskuddstrekk": a07_state["forskuddstrekk"],
                                        "sumArbeidsgiveravgift": a07_state["aga"],
                                    },
                                }
                            ],
                        },
                        "oppgave": {
                            "betalingsinformasjon": {
                                "sumForskuddstrekk": a07_state["forskuddstrekk"],
                                "sumArbeidsgiveravgift": a07_state["aga"],
                            },
                            "oppsummerteVirksomheter": {
                                "antallPersonerInnrapportert": {"antall": 2},
                                "inntekt": [
                                    {
                                        "fordel": "kontantytelse",
                                        "utloeserArbeidsgiveravgift": True,
                                        "inngaarIGrunnlagForTrekk": True,
                                        "beloep": a07_state["gross"],
                                        "loennsinntekt": {"beskrivelse": "fastloenn"},
                                    }
                                ],
                                "arbeidsgiveravgift": {
                                    "loennOgGodtgjoerelse": [
                                        {
                                            "sone": "1",
                                            "avgiftsgrunnlagBeloep": "50000.00",
                                            "prosentsatsForAvgiftsberegning": "14.1",
                                        }
                                    ],
                                    "tilskuddOgPremieTilPensjon": [
                                        {
                                            "sone": "1",
                                            "avgiftsgrunnlagBeloep": "1000.00",
                                            "prosentsatsForAvgiftsberegning": "14.1",
                                        }
                                    ],
                                },
                            },
                        },
                    }
                },
            )
        return httpx.Response(404)

    async def _no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(ske_amelding, "_sleep", _no_sleep)
    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(amelding_handler)),
    )

    # 1. Agent key submit MUST pause with 202 approval_pending (key_send).
    key_hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    held = client.post(
        f"/api/v1/companies/{cid}/amelding/send",
        json={"year": THIS_YEAR, "month": 3},
        headers=key_hdr,
    )
    assert held.status_code == 202, held.text
    assert held.json()["code"] == "approval_pending"

    # 2. Human submit succeeds and archives A02 XML.
    submitted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/send",
        json={"year": THIS_YEAR, "month": 3},
    )
    assert submitted.status_code == 201, submitted.text
    sub = submitted.json()
    sub_id = int(sub["id"])
    assert sub["status"] == "sendt"
    assert sub["is_replacement"] is False
    assert sub["forsendelses_id"] == "fors-1"
    assert sent_payloads[0][0].endswith(f"/innsending/{THIS_YEAR}-03/910000012")

    # Archived A02 XML is closed to agent keys (403) and readable by human.
    assert (
        client.get(
            f"/api/v1/companies/{cid}/amelding/innsendinger/{sub_id}/xml", headers=key_hdr
        ).status_code
        == 403
    )
    archived_xml = client.get(f"/api/v1/companies/{cid}/amelding/innsendinger/{sub_id}/xml")
    assert archived_xml.status_code == 200
    _assert_valid_a02_xsd(archived_xml.content, tmp_path)
    assert b"<erstatterMeldingsId>" not in archived_xml.content
    first_meldings_id = sub["idempotency_key"]
    assert f"<meldingsId>{first_meldings_id}</meldingsId>".encode() in archived_xml.content

    # 3. Poll A03 feedback: updates to godkjent and stores 76940524802 + KIDs + due dates.
    polled = write(
        client, "POST", f"/api/v1/companies/{cid}/amelding/innsendinger/{sub_id}/oppdater"
    )
    assert polled.status_code == 200, polled.text
    pb = polled.json()
    assert pb["status"] == "godkjent"
    assert pb["betaling_kontonummer"] == "76940524802"
    assert pb["forskuddstrekk_kid"] == "1234567890123"
    assert pb["forskuddstrekk_forfall"] == f"{THIS_YEAR}-03-26"
    assert pb["aga_kid"] == "9876543210987"
    assert pb["aga_forfall"] == f"{THIS_YEAR}-05-15"

    # 4. Resubmitting same month automatically links erstatterMeldingsId to the prior
    # accepted submission's meldingsId in both the OpenAPI JSON payload and archived XML!
    resub = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/send",
        json={"year": THIS_YEAR, "month": 3},
    )
    assert resub.status_code == 201, resub.text
    resub_body = resub.json()
    assert resub_body["is_replacement"] is True
    resub_json = json.loads(sent_payloads[1][2])
    assert resub_json["leveranse"]["erstatterMeldingsId"] == first_meldings_id
    assert resub_json["leveranse"]["kalendermaaned"] == f"{THIS_YEAR}-03"
    resub_xml = client.get(f"/api/v1/companies/{cid}/amelding/innsendinger/{resub_body['id']}/xml")
    assert resub_xml.status_code == 200
    _assert_valid_a02_xsd(resub_xml.content, tmp_path)
    assert f"<erstatterMeldingsId>{first_meldings_id}</erstatterMeldingsId>".encode() in (
        resub_xml.content
    )

    # 5. Local reconciliation against accepted A-melding matches LONN ledger to 0.00 kr!
    rec_local = client.get(
        f"/api/v1/companies/{cid}/amelding/avstemming",
        params={"year": THIS_YEAR, "month_from": 1, "month_to": 12},
    )
    assert rec_local.status_code == 200, rec_local.text
    rl = rec_local.json()
    assert rl["is_balanced"] is True
    assert rl["ledger_5000"] == "50000.00"
    assert rl["ledger_2600"] == "15000.00"
    assert rl["ledger_2770"] == "7191.00"
    assert rl["diff_gross"] == "0.00"
    assert rl["diff_forskuddstrekk"] == "0.00"
    assert rl["diff_aga"] == "0.00"

    # 6. Fetch official A07 with a 0.01 kr (1 øre) discrepancy on forskuddstrekk -> flagged!
    a07_state["forskuddstrekk"] = "-15000.01"
    a07_fetch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/avstemming/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 12},
    )
    assert a07_fetch.status_code == 200, a07_fetch.text
    af_body = a07_fetch.json()
    assert af_body["source"] == "a07"
    assert af_body["a07_reference"] == a07_order_id
    assert af_body["reported_aga_basis"] == "51000.00"
    assert af_body["is_balanced"] is False
    assert af_body["diff_forskuddstrekk"] == "0.01"
    assert len(af_body["discrepancies"]) == 1
    assert a07_state["polls"] == 1

    # 7. Annual Sammenstillingsoppgave list & GDPR-safe PDF (no fnr, unencrypted).
    sam_list = client.get(
        f"/api/v1/companies/{cid}/amelding/sammenstilling",
        params={"year": THIS_YEAR},
    )
    assert sam_list.status_code == 200, sam_list.text
    assert len(sam_list.json()["employees"]) == 1
    assert sam_list.json()["employees"][0]["total_gross"] == "50000.00"
    assert TENOR_FNR_1 not in sam_list.text

    sam_pdf = client.get(
        f"/api/v1/companies/{cid}/amelding/sammenstilling/{e1_id}/pdf",
        params={"year": THIS_YEAR},
    )
    assert sam_pdf.status_code == 200, sam_pdf.text
    assert sam_pdf.headers["content-type"] == "application/pdf"
    reader = PdfReader(io.BytesIO(sam_pdf.content))
    assert not reader.is_encrypted
    pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Sammenstillingsoppgave" in pdf_text
    assert "Kari Fastl" in pdf_text
    assert "50 000,00" in pdf_text
    assert TENOR_FNR_1 not in pdf_text
    assert "268293" not in pdf_text
    get_settings.cache_clear()


def test_a07_avstemming_base_url_resolves_prod_and_test_hosts() -> None:
    """A07 lives on dedicated Skatteetaten hosts, never under api.skatteetaten.no/api/amelding."""
    prod_cfg = Settings(
        skatteetaten_api_base_url="https://api.skatteetaten.no",
        skatteetaten_amelding_api_base_url=None,
        skatteetaten_amelding_avstemming_api_base_url=None,
    )
    assert (
        ske_amelding.avstemming_base_url(prod_cfg)
        == "https://ameldingavstemmingsrapport.api.skatteetaten.no/v1"
    )

    test_cfg = Settings(
        skatteetaten_api_base_url="https://api-test.sits.no",
        skatteetaten_amelding_api_base_url=None,
        skatteetaten_amelding_avstemming_api_base_url=None,
    )
    assert (
        ske_amelding.avstemming_base_url(test_cfg)
        == "https://ameldingavstemmingsrapport.api.skatteetaten-test.no/v1"
    )

    explicit_cfg = Settings(
        skatteetaten_api_base_url="https://api.skatteetaten.no",
        skatteetaten_amelding_avstemming_api_base_url="https://custom-a07.example/v1/",
    )
    assert ske_amelding.avstemming_base_url(explicit_cfg) == "https://custom-a07.example/v1"

    amelding_prod_override = Settings(
        skatteetaten_amelding_api_base_url="https://innrapporteringamelding.api.skatteetaten.no/v1",
        skatteetaten_amelding_avstemming_api_base_url=None,
    )
    assert (
        ske_amelding.avstemming_base_url(amelding_prod_override)
        == "https://ameldingavstemmingsrapport.api.skatteetaten.no/v1"
    )


@pytest.mark.asyncio
async def test_a07_ingen_data_and_204_return_zero_totals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INGEN_DATA and HTTP 204 return zero totals rather than failing with 502."""
    cfg = Settings(skatteetaten_api_base_url="https://api.skatteetaten.no")

    async def _no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(ske_amelding, "_sleep", _no_sleep)

    # Case 1: POST /bestillinger -> OPPRETTES -> poll -> INGEN_DATA.
    seen_urls: list[str] = []

    def ingen_data_handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.method == "POST" and request.url.path == "/v1/bestillinger":
            return httpx.Response(201, json={"id": "ord-empty", "status": "OPPRETTES"})
        if request.method == "GET" and request.url.path == "/v1/bestillinger/ord-empty":
            return httpx.Response(200, json={"id": "ord-empty", "status": "INGEN_DATA"})
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(ingen_data_handler)),
    )
    report = await ske_amelding.fetch_a07_reconciliation(
        "tok", opplysningspliktig="910000012", year=2026, month_from=1, month_to=12, settings=cfg
    )
    assert seen_urls == [
        "https://ameldingavstemmingsrapport.api.skatteetaten.no/v1/bestillinger",
        "https://ameldingavstemmingsrapport.api.skatteetaten.no/v1/bestillinger/ord-empty",
    ]
    assert report.reference == "ord-empty"
    assert report.sum_gross == Decimal("0.00")
    assert report.sum_forskuddstrekk == Decimal("0.00")
    assert report.sum_aga == Decimal("0.00")
    assert report.raw["status"] == "INGEN_DATA"

    # Case 2: KLAR -> GET /rapporter/{id} returns 204 No Content.
    def no_content_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/bestillinger":
            return httpx.Response(201, json={"id": "ord-204", "status": "KLAR"})
        if request.method == "GET" and request.url.path == "/v1/rapporter/ord-204":
            return httpx.Response(204)
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(no_content_handler)),
    )
    report_204 = await ske_amelding.fetch_a07_reconciliation(
        "tok", opplysningspliktig="910000012", year=2026, month_from=1, month_to=12, settings=cfg
    )
    assert report_204.reference == "ord-204"
    assert report_204.sum_gross == Decimal("0.00")


@pytest.mark.asyncio
async def test_a07_virksomhet_fallback_fradrag_dedup_and_error_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify virksomhet[] fallback, AGA deductions, superseded submission dedup, and 429/FEILET."""
    cfg = Settings(skatteetaten_api_base_url="https://api-test.sits.no")

    def full_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "ameldingavstemmingsrapport.api.skatteetaten-test.no"
        if request.method == "POST" and request.url.path == "/v1/bestillinger":
            return httpx.Response(201, json={"id": "ord-ok", "status": "KLAR"})
        if request.method == "GET" and request.url.path == "/v1/rapporter/ord-ok":
            return httpx.Response(
                200,
                json={
                    "mottatt": {
                        "avstemmingstidspunkt": "2026-04-02T12:00:00Z",
                        "fomKalendermaaned": "2026-01",
                        "tomKalendermaaned": "2026-03",
                        "opplysningspliktig": {
                            "norskIdentifikator": "910000012",
                            "navn": "Hemmelig Navn AS",
                            "innsendinger": [
                                {
                                    "innsender": "910000012",
                                    "innsenderVisningsnavn": "Ola Hemmelig",
                                    "kalendermaaned": "2026-03",
                                    "meldingsId": "m-old",
                                    "status": "GODKJENT",
                                    "mottattAvgiftOgTrekkTotalt": {
                                        "sumForskuddstrekk": "-9999",
                                        "sumArbeidsgiveravgift": "9999",
                                    },
                                },
                                {
                                    "innsender": "910000012",
                                    "innsenderVisningsnavn": "Ola Hemmelig",
                                    "kalendermaaned": "2026-03",
                                    "meldingsId": "m-new",
                                    "erstatterMeldingsId": "m-old",
                                    "status": "GODKJENT",
                                    "mottattAvgiftOgTrekkTotalt": {
                                        "sumForskuddstrekk": "-12000",
                                        "sumArbeidsgiveravgift": "5640",
                                    },
                                },
                            ],
                        },
                        "oppgave": {
                            "virksomhet": [
                                {
                                    "norskIdentifikator": "910000047",
                                    "navn": "Underenhet Hemmelig",
                                    "inntekt": [
                                        {
                                            "beloep": "45000.00",
                                            "loennsinntekt": {"beskrivelse": "fastloenn"},
                                        },
                                        {
                                            "beloep": "9000.00",
                                            "ytelseFraOffentlige": {"beskrivelse": "sykepenger"},
                                        },
                                    ],
                                    "forskuddstrekk": [{"beloep": "-12000"}],
                                    "arbeidsgiveravgift": {
                                        "loennOgGodtgjoerelse": [
                                            {
                                                "sone": "1",
                                                "avgiftsgrunnlagBeloep": "45000.00",
                                                "prosentsatsForAvgiftsberegning": "14.1",
                                            }
                                        ],
                                        "fradragIGrunnlagetForSone": [
                                            {
                                                "sone": "1",
                                                "avgiftsfradragBeloep": "5000.00",
                                                "prosentsatsForAvgiftsberegning": "14.1",
                                            }
                                        ],
                                    },
                                }
                            ]
                        },
                    }
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(full_handler)),
    )
    report = await ske_amelding.fetch_a07_reconciliation(
        "tok", opplysningspliktig="910000012", year=2026, month_from=1, month_to=3, settings=cfg
    )
    assert report.sum_gross == Decimal("45000.00")
    assert report.sum_forskuddstrekk == Decimal("12000.00")
    assert report.sum_aga_basis == Decimal("40000.00")
    assert report.sum_aga == Decimal("5640.00")
    assert len(report.months) == 1
    assert report.months[0].forskuddstrekk == Decimal("12000.00")
    assert "Hemmelig" not in json.dumps(report.raw)
    assert "910000012" not in json.dumps(report.raw)

    # 429 rate-limit response raises clear Norwegian error.
    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(429, json={"kode": "RL"}))
        ),
    )
    with pytest.raises(ske_amelding.SkatteetatenAmeldingError) as rate_err:
        await ske_amelding.fetch_a07_reconciliation(
            "tok",
            opplysningspliktig="910000012",
            year=2026,
            month_from=1,
            month_to=12,
            settings=cfg,
        )
    assert rate_err.value.status_code == 429

    # FEILET status raises clear Norwegian error.
    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(201, json={"id": "ord-fail", "status": "FEILET"})
            )
        ),
    )
    with pytest.raises(ske_amelding.SkatteetatenAmeldingError) as fail_err:
        await ske_amelding.fetch_a07_reconciliation(
            "tok",
            opplysningspliktig="910000012",
            year=2026,
            month_from=1,
            month_to=12,
            settings=cfg,
        )
    assert fail_err.value.code == "A07_FEILET"


def test_a02_xml_v2_3_pre_2026_landbruk_and_voluntary_extra_tax_xsd(tmp_path: Path) -> None:
    """Validate pre-2026 sumForskuddstrekk, landbruk F197 code, and frivillig tax against XSD."""
    payload = amelding_builder.AmeldingPayload(
        company_id=1,
        company_name="Fjord Gård AS",
        year=2025,
        month=6,
        period="2025-06",
        opplysningspliktig_orgnr="910000012",
        virksomhet_orgnr="910000047",
        run_ids=(1,),
        inntektsmottakere=(
            amelding_builder.AmeldingInntektsmottaker(
                employee_id=1,
                full_name="Ola Bonde",
                fnr_masked="268293 *****",
                fnr_plain=TENOR_FNR_1,
                arbeidsforhold=(
                    amelding_builder.AmeldingArbeidsforhold(
                        arbeidsforhold_id="AF-1",
                        employment_type="ordinaertArbeidsforhold",
                        start_date=date(2025, 1, 1),
                        end_date=date(2025, 6, 30),
                        end_reason="arbeidstakerHarSagtOppSelv",
                        occupation_code="6111101",
                        fte_percent=Decimal("100.00"),
                        hours_per_week=Decimal("37.50"),
                        remuneration_type="fastloenn",
                        working_time_scheme="ikkeSkift",
                    ),
                ),
                inntekter=(
                    amelding_builder.AmeldingInntekt(
                        beskrivelse="fastloenn",
                        beloep=Decimal("40000.00"),
                        utloeser_arbeidsgiveravgift=True,
                        inngaar_i_feriepengegrunnlag=True,
                        trekkpliktig=True,
                    ),
                ),
                forskuddstrekk=Decimal("-12500.00"),
                extra_forskuddstrekk=Decimal("1500.00"),
                gross_total=Decimal("40000.00"),
                holiday_pay_payout=Decimal("0.00"),
                otp_amount=Decimal("800.00"),
            ),
        ),
        arbeidsgiveravgift=(
            amelding_builder.AmeldingAgaLine(
                sone="4a",
                beregningsregel="landbruk",
                sats=Decimal("0.0510"),
                avgiftsgrunnlag=Decimal("40800.00"),
                beregnet_avgift=Decimal("2080.80"),
                wage_aga_basis=Decimal("40000.00"),
                otp_aga_basis=Decimal("800.00"),
            ),
        ),
        nav_refund_aga_lines=(),
        nav_refund_aga_basis=Decimal("0.00"),
        nav_refund_aga_amount=Decimal("0.00"),
        total_gross=Decimal("40000.00"),
        total_forskuddstrekk=Decimal("12500.00"),
        total_aga_basis=Decimal("40800.00"),
        total_aga=Decimal("2080.80"),
        total_otp=Decimal("800.00"),
        expected_forskuddstrekk_due_date=date(2025, 7, 15),
        expected_aga_due_date=date(2025, 7, 15),
        payment_account="76940524802",
        findings=(),
        forskuddstrekk_by_payday=(
            amelding_builder.AmeldingPaydayWithholding(
                payday=date(2025, 6, 25), amount=Decimal("12500.00")
            ),
        ),
    )

    xml_str = xmlwriter.build_a02_xml(
        payload,
        meldings_id="msg-2025-06-v2",
        erstatter_meldings_id="msg-2025-06-v1",
        leveringstidspunkt=datetime(2025, 7, 1, 8, 30, 0),
    )
    xml_bytes = xml_str.encode("utf-8")
    _assert_valid_a02_xsd(xml_bytes, tmp_path)

    root = ET.fromstring(xml_bytes)  # noqa: S314
    ns = {"a": AMELDING_NAMESPACE}
    # Pre-2026 uses sumForskuddstrekk (F522 forbids per-payday before 2026-01).
    assert (
        root.findtext(
            "a:Leveranse/a:oppgave/a:betalingsinformasjon/a:sumForskuddstrekk", namespaces=ns
        )
        == "12500"
    )
    assert (
        root.find(
            "a:Leveranse/a:oppgave/a:betalingsinformasjon/a:sumForskuddstrekkPerLoennsutbetalingsdato",
            namespaces=ns,
        )
        is None
    )
    assert (
        root.findtext(
            "a:Leveranse/a:oppgave/a:betalingsinformasjon/a:sumArbeidsgiveravgift", namespaces=ns
        )
        == "2081"
    )
    # Landbruk maps to F197 code jordOgSkogbrukFiskeri.
    assert (
        root.findtext(
            "a:Leveranse/a:oppgave/a:virksomhet/a:arbeidsgiveravgift/"
            "a:loennOgGodtgjoerelse/a:beregningskodeForArbeidsgiveravgift",
            namespaces=ns,
        )
        == "jordOgSkogbrukFiskeri"
    )
    # Voluntary extra tax splits into ordinaert (-11000) and frivillig (-1500).
    trekk_pairs = [
        (el.findtext("a:beskrivelse", namespaces=ns), el.findtext("a:beloep", namespaces=ns))
        for el in root.findall(".//a:inntektsmottaker/a:forskuddstrekk", namespaces=ns)
    ]
    assert trekk_pairs == [("ordinaert", "-11000"), ("frivillig", "-1500")]


def test_amelding_filed_elsewhere_mark_guard_and_withdraw(
    client: TestClient, payroll_pii_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Manual annet_program mark snapshots LONN, blocks re-submit, and withdraws cleanly."""
    del payroll_pii_key
    monkeypatch.setattr(amelding_service, "oslo_today", lambda: date(THIS_YEAR, 4, 10))
    cid, _ = _seed_employer_with_posted_run(client)

    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={"underenhet_orgnr": "910000047", "aga_zone": "1"},
        ).status_code
        == 200
    )

    # Future month and future filed_on are refused with 422.
    fut_month = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/annet-program",
        json={"year": THIS_YEAR, "month": 5, "filed_on": f"{THIS_YEAR}-04-05"},
    )
    assert fut_month.status_code == 422
    assert fut_month.json()["code"] == "invalid_amelding_data"

    fut_date = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/annet-program",
        json={"year": THIS_YEAR, "month": 3, "filed_on": f"{THIS_YEAR}-04-15"},
    )
    assert fut_date.status_code == 422
    assert fut_date.json()["code"] == "invalid_amelding_data"

    # Mark March (posted LONN run) as filed from another program without specifying amounts:
    # snapshots LONN totals automatically.
    marked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/annet-program",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "filed_on": f"{THIS_YEAR}-04-05",
            "note": "Sendt fra Fiken",
        },
    )
    assert marked.status_code == 201, marked.text
    row = marked.json()
    sub_id = int(row["id"])
    assert row["status"] == "annet_program"
    assert row["filed_elsewhere_source"] == "manuell"
    assert row["filed_elsewhere_on"] == f"{THIS_YEAR}-04-05"
    assert row["filed_elsewhere_note"] == "Sendt fra Fiken"
    assert row["total_gross"] == "50000.00"
    assert row["total_forskuddstrekk"] == "15000.00"
    assert row["total_aga"] == "7191.00"

    # Double-marking the same month is refused (with EN translation when requested).
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/annet-program",
        json={"year": THIS_YEAR, "month": 3, "filed_on": f"{THIS_YEAR}-04-05"},
        headers={"Accept-Language": "en"},
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "amelding_already_closed"
    assert "already marked as submitted from another program" in dup.json()["detail"]

    # Direct Myntos submission for a month marked annet_program is refused so we never
    # overwrite an external filing without withdrawing first.
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "mp-client-1")
    monkeypatch.setenv("MASKINPORTEN_JWK", '{"kty":"RSA"}')
    monkeypatch.setenv("SKATTEETATEN_AMELDING_API_BASE_URL", "https://amelding.test")
    get_settings.cache_clear()
    insert_system_user(
        client,
        cid,
        resources=(systemregister.AMELDING_RESOURCE,),
    )
    blocked_send = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/send",
        json={"year": THIS_YEAR, "month": 3},
    )
    assert blocked_send.status_code == 409
    assert blocked_send.json()["code"] == "amelding_already_closed"
    assert "meldingsId" in blocked_send.json()["detail"]

    # Local reconciliation counts annet_program submissions (0.00 kr diff against LONN).
    rec = client.get(
        f"/api/v1/companies/{cid}/amelding/avstemming",
        params={"year": THIS_YEAR, "month_from": 1, "month_to": 12},
    )
    assert rec.status_code == 200, rec.text
    assert rec.json()["is_balanced"] is True
    assert rec.json()["reported_gross"] == "50000.00"

    # No A02 XML or A03 poll exists on an annet_program row.
    assert (
        client.get(f"/api/v1/companies/{cid}/amelding/innsendinger/{sub_id}/xml").status_code == 404
    )
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/amelding/innsendinger/{sub_id}/oppdater"
        ).status_code
        == 409
    )

    # Withdrawing without external meldingsId or explicit confirmation is refused (422)
    # so Myntos never invites sending a duplicate original A-melding.
    unsafe_undo = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/innsendinger/{sub_id}/angre",
    )
    assert unsafe_undo.status_code == 422, unsafe_undo.text
    assert unsafe_undo.json()["code"] == "invalid_amelding_data"

    # Withdraw with explicit confirmation that it was never filed: moves to opphevet,
    # hidden by default, shown with include_withdrawn=true.
    undone = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/innsendinger/{sub_id}/angre",
        json={"confirm_not_filed_at_skatteetaten": True},
    )
    assert undone.status_code == 200, undone.text
    assert undone.json()["status"] == "opphevet"
    assert undone.json()["withdrawn_at"] is not None

    active_list = client.get(f"/api/v1/companies/{cid}/amelding").json()["submissions"]
    assert active_list == []
    full_list = client.get(
        f"/api/v1/companies/{cid}/amelding", params={"include_withdrawn": "true"}
    ).json()["submissions"]
    assert len(full_list) == 1 and full_list[0]["status"] == "opphevet"

    # Withdrawing again is refused with 409 amelding_not_filed_elsewhere.
    undone_again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/innsendinger/{sub_id}/angre",
    )
    assert undone_again.status_code == 409
    assert undone_again.json()["code"] == "amelding_not_filed_elsewhere"
    get_settings.cache_clear()


def test_a07_fetch_auto_syncs_unclosed_months_and_respects_withdrawals(
    client: TestClient, payroll_pii_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fetching A07 syncs unclosed past months (including 0-kr months) and respects withdrawals."""
    del payroll_pii_key
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "mp-client-1")
    monkeypatch.setenv("MASKINPORTEN_JWK", '{"kty":"RSA"}')
    monkeypatch.setenv("SKATTEETATEN_AMELDING_API_BASE_URL", "https://amelding.test")
    get_settings.cache_clear()
    monkeypatch.setattr(amelding_service, "oslo_today", lambda: date(THIS_YEAR, 4, 10))

    cid, _ = _seed_employer_with_posted_run(client)
    insert_system_user(
        client,
        cid,
        resources=(systemregister.AMELDING_AVSTEMMING_RESOURCE,),
    )
    monkeypatch.setattr(amelding_service, "get_token_provider", _StubTokenProvider)

    async def _no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(ske_amelding, "_sleep", _no_sleep)
    order_id = "a07-sync-order-1"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/bestillinger"):
            return httpx.Response(201, json={"id": order_id, "status": "KLAR"})
        if request.method == "GET" and request.url.path.endswith(f"/rapporter/{order_id}"):
            return httpx.Response(
                200,
                json={
                    "mottatt": {
                        "avstemmingstidspunkt": f"{THIS_YEAR}-04-10T09:00:00Z",
                        "fomKalendermaaned": f"{THIS_YEAR}-01",
                        "tomKalendermaaned": f"{THIS_YEAR}-03",
                        "opplysningspliktig": {
                            "norskIdentifikator": "910000012",
                            "innsendinger": [
                                {
                                    "kalendermaaned": f"{THIS_YEAR}-01",
                                    "meldingsId": "ext-m1",
                                    "status": "GODKJENT",
                                    "mottattAvgiftOgTrekkTotalt": {
                                        "sumForskuddstrekk": "-12000.00",
                                        "sumArbeidsgiveravgift": "5640.00",
                                    },
                                },
                                {
                                    # Zero-salary active-employment filing without totals block.
                                    "kalendermaaned": f"{THIS_YEAR}-02",
                                    "meldingsId": "ext-m2",
                                    "status": "GODKJENT",
                                },
                                {
                                    "kalendermaaned": f"{THIS_YEAR}-03",
                                    "meldingsId": "ext-m3",
                                    "status": "GODKJENT",
                                    "mottattAvgiftOgTrekkTotalt": {
                                        "sumForskuddstrekk": "-15000.00",
                                        "sumArbeidsgiveravgift": "7191.00",
                                    },
                                },
                            ],
                        },
                        "oppgave": {
                            "oppsummerteVirksomheter": {
                                "inntekt": [{"beloep": "50000.00", "loennsinntekt": {}}],
                                "forskuddstrekk": [{"beloep": "-27000.00"}],
                                "arbeidsgiveravgift": {
                                    "loennOgGodtgjoerelse": [
                                        {
                                            "sone": "1",
                                            "avgiftsgrunnlagBeloep": "51000.00",
                                            "prosentsatsForAvgiftsberegning": "14.1",
                                        }
                                    ]
                                },
                            },
                            "betalingsinformasjon": {
                                "sumForskuddstrekk": "-27000.00",
                                "sumArbeidsgiveravgift": "12831.00",
                            },
                        },
                    }
                },
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    monkeypatch.setattr(
        ske_amelding, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )

    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/avstemming/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 3},
    )
    assert first.status_code == 200, first.text
    f_body = first.json()
    assert f_body["confirmed_months"] == [f"{THIS_YEAR}-01", f"{THIS_YEAR}-02", f"{THIS_YEAR}-03"]
    assert f_body["synced_external_count"] == 3

    subs = client.get(f"/api/v1/companies/{cid}/amelding").json()["submissions"]
    by_period = {s["period"]: s for s in subs}
    assert set(by_period.keys()) == {f"{THIS_YEAR}-01", f"{THIS_YEAR}-02", f"{THIS_YEAR}-03"}
    assert by_period[f"{THIS_YEAR}-01"]["filed_elsewhere_source"] == "a07"
    assert by_period[f"{THIS_YEAR}-01"]["total_forskuddstrekk"] == "12000.00"
    assert by_period[f"{THIS_YEAR}-02"]["total_forskuddstrekk"] == "0.00"
    assert by_period[f"{THIS_YEAR}-03"]["total_gross"] == "50000.00"

    # Re-fetching A07 is idempotent (0 new external rows created).
    second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/avstemming/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 3},
    )
    assert second.status_code == 200, second.text
    assert second.json()["synced_external_count"] == 0

    # Withdrawing February is respected on subsequent A07 fetches.
    feb_id = int(by_period[f"{THIS_YEAR}-02"]["id"])
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/amelding/innsendinger/{feb_id}/angre"
        ).status_code
        == 200
    )
    third = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/avstemming/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 3},
    )
    assert third.status_code == 200, third.text
    assert third.json()["synced_external_count"] == 0
    remaining = {
        s["period"] for s in client.get(f"/api/v1/companies/{cid}/amelding").json()["submissions"]
    }
    assert remaining == {f"{THIS_YEAR}-01", f"{THIS_YEAR}-03"}
    get_settings.cache_clear()
