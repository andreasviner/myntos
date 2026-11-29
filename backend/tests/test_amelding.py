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
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pypdf import PdfReader

from myntos.amelding import service as amelding_service
from myntos.amelding.xmlwriter import AMELDING_NAMESPACE
from myntos.core.config import get_settings
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from tests.conftest import agent_header, insert_system_user, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company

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
    client: TestClient, payroll_pii_key: str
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

    # Raw A02 XML download works for human with ledger:write and is well-formed canonical XML.
    xml_resp = client.get(
        f"/api/v1/companies/{cid}/amelding/xml",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert xml_resp.status_code == 200, xml_resp.text
    root = ET.fromstring(xml_resp.content)  # noqa: S314
    ns = {"a": AMELDING_NAMESPACE}
    assert root.findtext("a:leveranse/a:kalendermaaned", namespaces=ns) == f"{THIS_YEAR}-03"
    assert root.findtext(
        "a:leveranse/a:opplysningspliktig/a:norskIdentifikator", namespaces=ns
    ) == ("910000012")
    assert (
        root.findtext("a:leveranse/a:oppgave/a:virksomhet/a:norskIdentifikator", namespaces=ns)
        == "910000047"
    )
    # Negative forskuddstrekk in A02 XML!
    tax_values = [
        el.text
        for el in root.findall(".//a:forskuddstrekk/a:beloep", namespaces=ns)
        if el.text is not None
    ]
    assert tax_values == ["-15000.00"]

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
    client: TestClient, payroll_pii_key: str, monkeypatch: pytest.MonkeyPatch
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
    monkeypatch.setattr(amelding_service, "get_token_provider", lambda: _StubTokenProvider())

    sent_payloads: list[tuple[str, str, bytes]] = []
    a07_state = {"forskuddstrekk": "15000.00", "gross": "50000.00", "aga": "7191.00"}

    def amelding_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and "/innsending/" in request.url.path:
            idem = request.headers.get("idempotencyKey", "")
            assert idem, "missing idempotencyKey header"
            sent_payloads.append((request.url.path, idem, request.content))
            return httpx.Response(
                201,
                json={
                    "forsendelsesId": f"fors-{len(sent_payloads)}",
                    "dialogId": "dlg-001",
                    "status": "MOTTATT",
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
        if request.method == "GET" and "/avstemming/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "avstemmingsreferanse": "A07-2026-001",
                    "sumBruttoloenn": a07_state["gross"],
                    "sumForskuddstrekk": a07_state["forskuddstrekk"],
                    "sumArbeidsgiveravgift": a07_state["aga"],
                    "sumAvgiftsgrunnlag": "51000.00",
                },
            )
        return httpx.Response(404)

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
    assert b"<erstatningsmelding>" not in archived_xml.content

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

    # 4. Resubmitting same month automatically sends an erstatningsmelding!
    resub = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/send",
        json={"year": THIS_YEAR, "month": 3},
    )
    assert resub.status_code == 201, resub.text
    assert resub.json()["is_replacement"] is True
    assert b"<erstatningsmelding>true</erstatningsmelding>" in sent_payloads[1][2]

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
    a07_state["forskuddstrekk"] = "15000.01"
    a07_fetch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/avstemming/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 12},
    )
    assert a07_fetch.status_code == 200, a07_fetch.text
    af_body = a07_fetch.json()
    assert af_body["source"] == "a07"
    assert af_body["a07_reference"] == "A07-2026-001"
    assert af_body["is_balanced"] is False
    assert af_body["diff_forskuddstrekk"] == "0.01"
    assert len(af_body["discrepancies"]) == 1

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
