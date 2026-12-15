"""Comprehensive tests for Altinn A07 Payroll Bootstrap (live fetch + JSON/XML file upload).

Covers:
- Live Skatteetaten A07 fetch (`utenInntektsmottakere=False`) dry-run & apply:
  - Creates employees with Fernet-encrypted fnr, returns strictly masked fnr ONLY
    (never plaintext fnr in JSON responses).
  - Creates employments preserving exact ``arbeidsforhold_id`` values.
  - Updates ``PayrollSettings.underenhet_orgnr`` and ``aga_zone``.
  - Agent keys pause with 202 ``approval_pending`` (``key_send``).
- Idempotency: re-importing the same A07 skips existing employees & employments without
  duplicating, never overwrites existing bank accounts or skattekort, and adds only newly
  discovered employments.
- File upload (both A07 JSON and A07 XML) dry-run & apply without a systembruker:
  - Prevents double-counting when both ``oppsummerteVirksomheter`` and ``virksomhet[]`` exist.
  - Refuses wrong ``opplysningspliktig`` orgnr with HTTP 422 ``invalid_amelding_data``.
  - Refuses XXE / DTD payloads with HTTP 422 ``invalid_amelding_data``.
  - Gracefully skips invalid employee fnr without crashing or echoing the bad fnr.
  - Defaults missing employee names to ``Ansatt <DDMMYY>``.
- Read-only A07 reconciliation snapshot & strict prohibition on synthetic monthly payroll runs:
  - Applying an A07 report (file or live) stores an ``AmeldingReconciliation`` snapshot
    when ``save_reconciliation=True`` (default), while creating ZERO ``PayrollRun`` rows,
    ZERO payslips, and ZERO ``LONN`` ledger vouchers.
  - Full-year A07 reports (``01``-``12``) NEVER leak accumulated annual salary into a
    December payroll run or December A-melding preview.
  - Explicitly passing ``import_ytd_payroll=True`` is refused with HTTP 422
    ``invalid_amelding_data`` on both routes without modifying the database.
  - Passing ``save_reconciliation=False`` skips storing the reconciliation snapshot.
- Strict company isolation & permission checks:
  - Viewer (``viewer`` / Leser) receives 403 ``permission_denied`` on both endpoints.
  - Another organization's user receives 404 on both endpoints.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.amelding import a07_import
from myntos.amelding import service as amelding_service
from myntos.core.config import get_settings
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from tests.conftest import agent_header, insert_system_user, join_company, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company

TENOR_FNR_1 = "26829398612"
TENOR_FNR_2 = "08866995401"
INVALID_FNR = "12345678901"

COMPANY_ORGNR = "910000012"
UNDERENHET_ORGNR = "910000047"
OTHER_ORGNR = "915933149"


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
        return "stub-a07-import-token"


def _sample_a07_json(
    *,
    opplysningspliktig: str = COMPANY_ORGNR,
    virksomhet: str = UNDERENHET_ORGNR,
    aga_zone: str = "2",
    year: int = THIS_YEAR,
    month_from: int = 1,
    month_to: int = 6,
    extra_employment_for_first: bool = False,
    include_invalid_fnr: bool = False,
    omit_second_name: bool = False,
) -> dict[str, Any]:
    emp1_afs: list[dict[str, Any]] = [
        {
            "arbeidsforholdId": "AF-OLD-100",
            "typeArbeidsforhold": "ordinaertArbeidsforhold",
            "startdato": f"{year}-01-01",
            "yrke": "1120105",
            "stillingsprosent": "100.0",
            "antallTimerPrUkeSomEnFullStillingTilsvarer": "37.5",
            "avloenningstype": "fastloenn",
            "arbeidstidsordning": "ikkeSkift",
        }
    ]
    if extra_employment_for_first:
        emp1_afs.append(
            {
                "arbeidsforholdId": "AF-OLD-101",
                "typeArbeidsforhold": "ordinaertArbeidsforhold",
                "startdato": f"{year}-03-01",
                "yrke": "2512101",
                "stillingsprosent": "20.0",
                "antallTimerPrUkeSomEnFullStillingTilsvarer": "37.5",
                "avloenningstype": "timeloenn",
                "arbeidstidsordning": "ikkeSkift",
            }
        )

    emp2_rec: dict[str, Any] = {
        "norskIdentifikator": TENOR_FNR_2,
        "arbeidsforhold": [
            {
                "arbeidsforholdId": "AF-OLD-200",
                "typeArbeidsforhold": "ordinaertArbeidsforhold",
                "startdato": f"{year}-02-01",
                "yrke": "2512101",
                "stillingsprosent": "80.0",
                "antallTimerPrUkeSomEnFullStillingTilsvarer": "37.5",
                "avloenningstype": "fastloenn",
                "arbeidstidsordning": "ikkeSkift",
            }
        ],
        "inntekt": [
            {
                "beloep": "120000.00",
                "inngaarIGrunnlagForFeriepenger": True,
                "loennsinntekt": {"beskrivelse": "fastloenn"},
            }
        ],
        "forskuddstrekk": [{"beloep": "-36000.00"}],
    }
    if not omit_second_name:
        emp2_rec["identifiserendeInformasjon"] = {"navn": "Per Utvikler"}

    recipients: list[dict[str, Any]] = [
        {
            "norskIdentifikator": TENOR_FNR_1,
            "identifiserendeInformasjon": {"navn": "Kari Dagligleder"},
            "arbeidsforhold": emp1_afs,
            "inntekt": [
                {
                    "beloep": "180000.00",
                    "inngaarIGrunnlagForFeriepenger": True,
                    "loennsinntekt": {"beskrivelse": "fastloenn"},
                }
            ],
            "forskuddstrekk": [{"beloep": "-54000.00"}],
        },
        emp2_rec,
    ]
    if include_invalid_fnr:
        recipients.append(
            {
                "norskIdentifikator": INVALID_FNR,
                "navn": "Ugyldig Person",
                "arbeidsforhold": [],
                "inntekt": [],
                "forskuddstrekk": [],
            }
        )

    return {
        "mottatt": {
            "avstemmingstidspunkt": f"{year}-07-02T09:15:00Z",
            "fomKalendermaaned": f"{year}-{month_from:02d}",
            "tomKalendermaaned": f"{year}-{month_to:02d}",
            "opplysningspliktig": {
                "norskIdentifikator": opplysningspliktig,
                "navn": "Bootstrap AS",
            },
            "oppgave": {
                "betalingsinformasjon": {
                    "sumForskuddstrekk": "-90000.00",
                    "sumArbeidsgiveravgift": "31800.00",
                },
                "oppsummerteVirksomheter": {
                    "antallPersonerInnrapportert": {"antall": len(recipients)},
                    "inntekt": [
                        {
                            "beloep": "300000.00",
                            "loennsinntekt": {"beskrivelse": "fastloenn"},
                        }
                    ],
                    "arbeidsgiveravgift": {
                        "loennOgGodtgjoerelse": [
                            {
                                "sone": aga_zone,
                                "avgiftsgrunnlagBeloep": "300000.00",
                                "prosentsatsForAvgiftsberegning": "10.6",
                            }
                        ]
                    },
                },
                "virksomhet": [
                    {
                        "norskIdentifikator": virksomhet,
                        "inntektsmottaker": recipients,
                    }
                ],
            },
        }
    }


def _sample_a07_xml(
    *,
    opplysningspliktig: str = COMPANY_ORGNR,
    virksomhet: str = UNDERENHET_ORGNR,
    aga_zone: str = "1",
    year: int = THIS_YEAR,
) -> bytes:
    xml_str = f"""<?xml version="1.0" encoding="UTF-8"?>
<melding xmlns="urn:no:edag:melding:avstemmingsinformasjon:v1">
  <mottatt>
    <avstemmingstidspunkt>{year}-07-02T10:00:00Z</avstemmingstidspunkt>
    <fomKalendermaaned>{year}-01</fomKalendermaaned>
    <tomKalendermaaned>{year}-06</tomKalendermaaned>
    <opplysningspliktig>
      <norskIdentifikator>{opplysningspliktig}</norskIdentifikator>
      <navn>Bootstrap XML AS</navn>
    </opplysningspliktig>
    <oppgave>
      <betalingsinformasjon>
        <sumForskuddstrekk>-90000.00</sumForskuddstrekk>
        <sumArbeidsgiveravgift>42300.00</sumArbeidsgiveravgift>
      </betalingsinformasjon>
      <oppsummerteVirksomheter>
        <inntekt>
          <beloep>300000.00</beloep>
          <loennsinntekt>
            <beskrivelse>fastloenn</beskrivelse>
          </loennsinntekt>
        </inntekt>
        <arbeidsgiveravgift>
          <loennOgGodtgjoerelse>
            <sone>{aga_zone}</sone>
            <avgiftsgrunnlagBeloep>300000.00</avgiftsgrunnlagBeloep>
            <prosentsatsForAvgiftsberegning>14.1</prosentsatsForAvgiftsberegning>
          </loennOgGodtgjoerelse>
        </arbeidsgiveravgift>
      </oppsummerteVirksomheter>
      <virksomhet>
        <norskIdentifikator>{virksomhet}</norskIdentifikator>
        <inntektsmottaker>
          <norskIdentifikator>{TENOR_FNR_1}</norskIdentifikator>
          <identifiserendeInformasjon>
            <navn>Kari XML</navn>
          </identifiserendeInformasjon>
          <arbeidsforhold>
            <arbeidsforholdId>XML-AF-1</arbeidsforholdId>
            <typeArbeidsforhold>ordinaertArbeidsforhold</typeArbeidsforhold>
            <startdato>{year}-01-01</startdato>
            <yrke>1120105</yrke>
            <stillingsprosent>100.00</stillingsprosent>
            <antallTimerPrUkeSomEnFullStillingTilsvarer>37.50</antallTimerPrUkeSomEnFullStillingTilsvarer>
            <avloenningstype>fastloenn</avloenningstype>
            <arbeidstidsordning>ikkeSkift</arbeidstidsordning>
          </arbeidsforhold>
          <inntekt>
            <beloep>180000.00</beloep>
            <inngaarIGrunnlagForFeriepenger>true</inngaarIGrunnlagForFeriepenger>
            <loennsinntekt><beskrivelse>fastloenn</beskrivelse></loennsinntekt>
          </inntekt>
          <forskuddstrekk><beloep>-54000.00</beloep></forskuddstrekk>
        </inntektsmottaker>
        <inntektsmottaker>
          <norskIdentifikator>{TENOR_FNR_2}</norskIdentifikator>
          <arbeidsforhold>
            <arbeidsforholdId>XML-AF-2</arbeidsforholdId>
            <typeArbeidsforhold>ordinaertArbeidsforhold</typeArbeidsforhold>
            <startdato>{year}-02-01</startdato>
            <yrke>2512101</yrke>
            <stillingsprosent>80.00</stillingsprosent>
            <antallTimerPrUkeSomEnFullStillingTilsvarer>37.50</antallTimerPrUkeSomEnFullStillingTilsvarer>
            <avloenningstype>fastloenn</avloenningstype>
            <arbeidstidsordning>ikkeSkift</arbeidstidsordning>
          </arbeidsforhold>
          <inntekt>
            <beloep>120000.00</beloep>
            <inngaarIGrunnlagForFeriepenger>true</inngaarIGrunnlagForFeriepenger>
            <loennsinntekt><beskrivelse>fastloenn</beskrivelse></loennsinntekt>
          </inntekt>
          <forskuddstrekk><beloep>-36000.00</beloep></forskuddstrekk>
        </inntektsmottaker>
      </virksomhet>
    </oppgave>
  </mottatt>
</melding>
"""
    return xml_str.encode("utf-8")


def _create_fresh_company(client: TestClient, orgnr: str = COMPANY_ORGNR) -> int:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=orgnr, name="Bootstrap AS")
    return int(company["id"])


def test_a07_live_fetch_dry_run_apply_idempotency_and_agent_key(
    client: TestClient, payroll_pii_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    del payroll_pii_key
    cid = _create_fresh_company(client)
    insert_system_user(client, cid, resources=(systemregister.AMELDING_AVSTEMMING_RESOURCE,))
    monkeypatch.setenv("SKATTEETATEN_AMELDING_API_BASE_URL", "https://amelding.test")
    get_settings.cache_clear()
    monkeypatch.setattr(amelding_service, "is_amelding_available", lambda _cfg=None: True)
    monkeypatch.setattr(a07_import, "get_token_provider", _StubTokenProvider)

    order_id = "019a2222-3333-7444-8555-666666666666"
    state: dict[str, Any] = {"extra_af": False, "seen_orders": []}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/bestillinger"):
            payload = json.loads(request.content)
            state["seen_orders"].append(payload)
            assert payload["utenInntektsmottakere"] is False
            assert payload["opplysningspliktig"] == COMPANY_ORGNR
            return httpx.Response(201, json={"id": order_id, "status": "OPPRETTES"})
        if request.method == "GET" and request.url.path.endswith(f"/bestillinger/{order_id}"):
            return httpx.Response(200, json={"id": order_id, "status": "KLAR"})
        if request.method == "GET" and request.url.path.endswith(f"/rapporter/{order_id}"):
            return httpx.Response(
                200,
                json=_sample_a07_json(extra_employment_for_first=state["extra_af"]),
            )
        return httpx.Response(404)

    async def _no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(ske_amelding, "_sleep", _no_sleep)
    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    # 1. Agent key MUST pause with 202 approval_pending (key_send).
    key_hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    held = client.post(
        f"/api/v1/companies/{cid}/amelding/import-a07/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 6, "dry_run": True},
        headers=key_hdr,
    )
    assert held.status_code == 202, held.text
    assert held.json()["code"] == "approval_pending"

    # 2. Dry-run preview: returns full breakdown, masked fnr ONLY, writes nothing to DB.
    preview_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 6, "dry_run": True},
    )
    assert preview_resp.status_code == 200, preview_resp.text
    assert TENOR_FNR_1 not in preview_resp.text
    assert TENOR_FNR_2 not in preview_resp.text
    prev = preview_resp.json()
    assert prev["dry_run"] is True
    assert prev["source"] == "skatteetaten_a07"
    assert prev["virksomhet_orgnr"] == UNDERENHET_ORGNR
    assert prev["aga_zone"] == "2"
    assert prev["will_update_settings"] is True
    assert prev["settings_updated"] is False
    assert prev["employees_created"] == 2
    assert prev["employments_created"] == 2
    assert prev["sum_gross"] == "300000.00"
    assert prev["sum_forskuddstrekk"] == "90000.00"
    assert prev["sum_aga"] == "31800.00"
    assert prev["recipients"][0]["fnr_masked"] == "268293 *****"
    assert prev["recipients"][0]["action"] == "opprettes"

    # Verify dry-run wrote ZERO employees to DB.
    emp_list_before = client.get(f"/api/v1/companies/{cid}/lonn/ansatte").json()
    assert emp_list_before == []

    # 3. Apply import (dry_run=False): creates employees, employments, and updates PayrollSettings.
    apply_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 6, "dry_run": False},
    )
    assert apply_resp.status_code == 200, apply_resp.text
    assert TENOR_FNR_1 not in apply_resp.text
    assert TENOR_FNR_2 not in apply_resp.text
    applied = apply_resp.json()
    assert applied["dry_run"] is False
    assert applied["settings_updated"] is True
    assert applied["employees_created"] == 2
    assert applied["employments_created"] == 2

    settings_resp = client.get(f"/api/v1/companies/{cid}/lonn/innstillinger").json()
    assert settings_resp["underenhet_orgnr"] == UNDERENHET_ORGNR
    assert settings_resp["aga_zone"] == "2"

    emps = client.get(f"/api/v1/companies/{cid}/lonn/ansatte").json()
    assert len(emps) == 2
    kari = next(e for e in emps if e["full_name"] == "Kari Dagligleder")
    assert kari["fnr_masked"] == "268293 *****"
    assert [a["arbeidsforhold_id"] for a in kari["employments"]] == ["AF-OLD-100"]

    # Set bank account & skattekort on Kari to prove re-import NEVER overwrites them!
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/lonn/ansatte/{kari['id']}",
            json={"bank_account": "12345678903"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{kari['id']}/skattekort",
            json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "32.00"},
        ).status_code
        == 200
    )

    # 4. Idempotent re-import with one additional employment (AF-OLD-101) for Kari.
    state["extra_af"] = True
    reimport_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 6, "dry_run": False},
    )
    assert reimport_resp.status_code == 200, reimport_resp.text
    reimp = reimport_resp.json()
    assert reimp["will_update_settings"] is False
    assert reimp["settings_updated"] is False
    assert reimp["employees_created"] == 0
    assert reimp["employees_existing"] == 2
    assert reimp["employments_created"] == 1
    assert reimp["employments_existing"] == 2

    emps_after = client.get(f"/api/v1/companies/{cid}/lonn/ansatte").json()
    assert len(emps_after) == 2
    kari_after = next(e for e in emps_after if e["id"] == kari["id"])
    assert kari_after["bank_account"] == "12345678903"
    assert kari_after["skattekort_type"] == "prosentkort"
    assert kari_after["skattekort_prosent"] == "32.00"
    assert sorted(a["arbeidsforhold_id"] for a in kari_after["employments"]) == [
        "AF-OLD-100",
        "AF-OLD-101",
    ]
    get_settings.cache_clear()


def test_a07_file_upload_json_xml_validation_and_xxe_safety(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    cid = _create_fresh_company(client)

    # 1. Wrong orgnr in A07 JSON -> 422 invalid_amelding_data.
    wrong_org_bytes = json.dumps(_sample_a07_json(opplysningspliktig=OTHER_ORGNR)).encode("utf-8")
    wrong_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=true",
        files={"file": ("a07-wrong.json", wrong_org_bytes, "application/json")},
    )
    assert wrong_resp.status_code == 422, wrong_resp.text
    assert wrong_resp.json()["code"] == "invalid_amelding_data"

    # 2. XXE attack in XML upload -> 422 invalid_amelding_data (refused by xml_safe!).
    xxe_payload = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b"<melding><mottatt><oppgave>&xxe;</oppgave></mottatt></melding>"
    )
    xxe_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=true",
        files={"file": ("xxe.xml", xxe_payload, "application/xml")},
    )
    assert xxe_resp.status_code == 422, xxe_resp.text
    assert xxe_resp.json()["code"] == "invalid_amelding_data"

    # 3. Empty/malformed file -> 422 invalid_amelding_data.
    bad_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=true",
        files={"file": ("garbage.txt", b"not json or xml", "text/plain")},
    )
    assert bad_resp.status_code == 422
    assert bad_resp.json()["code"] == "invalid_amelding_data"

    # 4. A07 JSON with invalid fnr + missing name for employee 2: skips bad fnr cleanly!
    mixed_bytes = json.dumps(
        _sample_a07_json(include_invalid_fnr=True, omit_second_name=True)
    ).encode("utf-8")
    json_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=true",
        files={"file": ("a07.json", mixed_bytes, "application/json")},
    )
    assert json_prev.status_code == 200, json_prev.text
    assert TENOR_FNR_1 not in json_prev.text
    assert TENOR_FNR_2 not in json_prev.text
    assert INVALID_FNR not in json_prev.text
    jp = json_prev.json()
    assert jp["source"] == "fil"
    assert jp["employees_created"] == 2
    assert jp["invalid_recipients_skipped"] == 1
    assert any(r["action"] == "ugyldig_fnr" for r in jp["recipients"])
    unnamed = next(r for r in jp["recipients"] if r["fnr_masked"] == "088669 *****")
    assert unnamed["full_name"] == "Ansatt 088669"

    # 5. A07 XML upload (no systembruker needed!) dry-run + apply without double-counting.
    xml_bytes = _sample_a07_xml()
    xml_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=true",
        files={"file": ("a07.xml", xml_bytes, "application/xml")},
    )
    assert xml_prev.status_code == 200, xml_prev.text
    xp = xml_prev.json()
    # Both oppsummerteVirksomheter and virksomhet are present -> must NOT double-count 300k -> 600k!
    assert xp["sum_gross"] == "300000.00"
    assert xp["sum_forskuddstrekk"] == "90000.00"
    assert xp["sum_aga"] == "42300.00"
    assert xp["aga_zone"] == "1"
    assert xp["virksomhet_orgnr"] == UNDERENHET_ORGNR
    assert xp["employees_created"] == 2
    assert xp["employments_created"] == 2

    xml_apply = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=false",
        files={"file": ("a07.xml", xml_bytes, "application/xml")},
    )
    assert xml_apply.status_code == 200, xml_apply.text
    assert TENOR_FNR_1 not in xml_apply.text
    assert TENOR_FNR_2 not in xml_apply.text
    xa = xml_apply.json()
    assert xa["employees_created"] == 2
    assert xa["employments_created"] == 2
    assert xa["settings_updated"] is True

    emps = client.get(f"/api/v1/companies/{cid}/lonn/ansatte").json()
    assert len(emps) == 2
    af_ids = sorted(a["arbeidsforhold_id"] for e in emps for a in e["employments"])
    assert af_ids == ["XML-AF-1", "XML-AF-2"]


def test_a07_import_saves_reconciliation_without_creating_payroll_run_or_december_leak(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    cid = _create_fresh_company(client)
    # Full-year Jan-Dec A07 file (typical Altinn download) must NEVER create a December payslip
    # or leak full-year gross salary into December's A-melding preview.
    full_year_json = json.dumps(
        _sample_a07_json(aga_zone="1", year=THIS_YEAR, month_from=1, month_to=12)
    ).encode("utf-8")

    # 1. Passing deprecated import_ytd_payroll=true is explicitly refused (422) on both routes.
    refused_file = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=false&import_ytd_payroll=true",
        files={"file": ("a07-full-year.json", full_year_json, "application/json")},
    )
    assert refused_file.status_code == 422, refused_file.text
    assert refused_file.json()["code"] == "invalid_amelding_data"

    refused_live = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/hent",
        headers={"Accept-Language": "en"},
        json={
            "year": THIS_YEAR,
            "month_from": 1,
            "month_to": 12,
            "import_ytd_payroll": True,
            "dry_run": True,
        },
    )
    assert refused_live.status_code == 422, refused_live.text
    assert refused_live.json()["code"] == "invalid_amelding_data"
    assert "no longer posts a combined historical payroll run" in refused_live.json()["detail"]

    # Nothing was created when import_ytd_payroll=true was refused.
    assert client.get(f"/api/v1/companies/{cid}/lonn/kjoringer").json() == []
    assert client.get(f"/api/v1/companies/{cid}/lonn/ansatte").json() == []

    # 2. Apply with save_reconciliation=false: imports employees/employments/settings only,
    #    saves no reconciliation row, and creates ZERO payroll runs.
    no_rec_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=false&save_reconciliation=false",
        files={"file": ("a07-full-year.json", full_year_json, "application/json")},
    )
    assert no_rec_resp.status_code == 200, no_rec_resp.text
    no_rec_body = no_rec_resp.json()
    assert no_rec_body["employees_created"] == 2
    assert no_rec_body["employments_created"] == 2
    assert no_rec_body["ytd_payroll_imported"] is False
    assert no_rec_body["payroll_run_id"] is None
    assert no_rec_body["voucher_number"] is None
    assert no_rec_body["reconciliation_id"] is None
    assert client.get(f"/api/v1/companies/{cid}/lonn/kjoringer").json() == []

    # 3. Apply with save_reconciliation=true (default): idempotently skips existing employees
    #    and saves a read-only A07 reconciliation snapshot without posting any PayrollRun or GL.
    applied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=false&save_reconciliation=true",
        files={"file": ("a07-full-year.json", full_year_json, "application/json")},
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["employees_created"] == 0
    assert body["employees_existing"] == 2
    assert body["ytd_payroll_imported"] is False
    assert body["payroll_run_id"] is None
    assert body["voucher_number"] is None
    assert body["reconciliation_id"] is not None
    assert body["year"] == THIS_YEAR
    assert body["month_from"] == 1
    assert body["month_to"] == 12

    # ZERO payroll runs were created (no bogus December payslip!).
    assert client.get(f"/api/v1/companies/{cid}/lonn/kjoringer").json() == []

    # December A-melding preview reports 0.00 gross (only active employments), NEVER 300 000!
    dec_preview = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis",
        params={"year": THIS_YEAR, "month": 12},
    )
    assert dec_preview.status_code == 200, dec_preview.text
    dec_body = dec_preview.json()
    assert dec_body["total_gross"] == "0.00"
    assert dec_body["total_forskuddstrekk"] == "0.00"
    assert dec_body["run_ids"] == []
    assert len(dec_body["inntektsmottakere"]) == 2

    # A07 reconciliation snapshot is stored and visible under /amelding/avstemming.
    rec = client.get(
        f"/api/v1/companies/{cid}/amelding/avstemming",
        params={"year": THIS_YEAR, "month_from": 1, "month_to": 12},
    )
    assert rec.status_code == 200, rec.text
    rec_body = rec.json()
    assert rec_body["source"] == "a07"
    assert rec_body["reported_gross"] == "300000.00"
    assert rec_body["reported_forskuddstrekk"] == "90000.00"
    assert rec_body["reported_aga"] == "31800.00"
    assert rec_body["ledger_5000"] == "0.00"
    assert rec_body["ledger_2600"] == "0.00"
    assert rec_body["ledger_2770"] == "0.00"
    assert rec_body["is_balanced"] is False
    assert len(rec_body["discrepancies"]) == 3


def test_a07_import_permissions_and_company_isolation(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    cid = _create_fresh_company(client)
    json_bytes = json.dumps(_sample_a07_json()).encode("utf-8")

    # 1. Viewer (Leser) in the same company gets 403 permission_denied on both routes.
    join_company(client, cid, email="leser-a07@example.no", role="viewer", full_name="Leser A07")
    v_hent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 6, "dry_run": True},
    )
    assert v_hent.status_code == 403
    assert v_hent.json()["code"] == "permission_denied"

    v_fil = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=true",
        files={"file": ("a07.json", json_bytes, "application/json")},
    )
    assert v_fil.status_code == 403
    assert v_fil.json()["code"] == "permission_denied"

    # 2. A user in a completely different organization gets 404 on both routes.
    write(client, "POST", "/api/v1/auth/logout")
    other_session = register(client, "stranger-a07@example.no", full_name="Fremmed Bruker")
    create_company(
        client,
        other_session["memberships"][0]["organization_id"],
        orgnr=OTHER_ORGNR,
        name="Annet Selskap AS",
    )

    o_hent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 6, "dry_run": True},
    )
    assert o_hent.status_code == 404

    o_fil = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=true",
        files={"file": ("a07.json", json_bytes, "application/json")},
    )
    assert o_fil.status_code == 404


def _make_text_pdf(lines: list[str]) -> bytes:
    """Build a tiny, valid single-page PDF with Helvetica text streams readable by pypdf."""
    ops: list[str] = ["BT", "/F1 11 Tf", "50 760 Td", "15 TL"]
    for idx, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx == 0:
            ops.append(f"({escaped}) Tj")
        else:
            ops.append(f"T* ({escaped}) Tj")
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ),
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode("ascii")
        + stream
        + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def test_parse_amelding_pdf_text_and_upload_flow(client: TestClient, payroll_pii_key: str) -> None:
    del payroll_pii_key
    prev_year = THIS_YEAR - 1

    # 1. Pure unit test on multi-month A07 PDF text
    parsed = ske_amelding.parse_amelding_pdf_text(
        f"A-melding avstemmingsrapport (A07)\n"
        f"Opplysningspliktig: {COMPANY_ORGNR}\n"
        f"Virksomhetsnummer: {UNDERENHET_ORGNR}\n"
        f"Avgiftssone: 2\n"
        f"Periode: {prev_year}-01 til {prev_year}-03\n"
        f"Referanse: A07-PDF-99\n"
        f"Sum bruttolønn: 150 000,00\n"
        f"Sum forskuddstrekk: -45 000,00\n"
        f"Grunnlag for arbeidsgiveravgift: 150 000,00\n"
        f"Sum arbeidsgiveravgift: 15 900,00\n"
    )
    assert parsed.opplysningspliktig_orgnr == COMPANY_ORGNR
    assert parsed.virksomhet_orgnr == UNDERENHET_ORGNR
    assert parsed.aga_zone == "2"
    assert parsed.year == prev_year
    assert parsed.month_from == 1
    assert parsed.month_to == 3
    assert [m.period for m in parsed.months] == [
        f"{prev_year}-01",
        f"{prev_year}-02",
        f"{prev_year}-03",
    ]
    assert str(parsed.sum_gross) == "150000.00"
    assert str(parsed.sum_forskuddstrekk) == "45000.00"
    assert str(parsed.sum_aga) == "15900.00"
    assert parsed.safe_raw["format"] == "pdf"

    # 2. End-to-end PDF upload via HTTP API (dry-run preview + apply + reconciliation + auto-mark)
    cid = _create_fresh_company(client)
    pdf_bytes = _make_text_pdf(
        [
            "Skatteetaten - Avstemmingsrapport A-melding (A07)",
            f"Opplysningspliktig: {COMPANY_ORGNR}",
            f"Underenhet: {UNDERENHET_ORGNR}",
            "Avgiftssone: 1",
            f"Periode: {prev_year}-01 til {prev_year}-02",
            "Referanse: PDF-REF-1",
            "Sum bruttolonn: 100 000,00",
            "Sum forskuddstrekk: 30 000,00",
            "Grunnlag arbeidsgiveravgift: 100 000,00",
            "Sum arbeidsgiveravgift: 14 100,00",
        ]
    )

    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=true",
        files={"file": ("amelding.pdf", pdf_bytes, "application/pdf")},
    )
    assert preview.status_code == 200, preview.text
    pbody = preview.json()
    assert pbody["source"] == "pdf"
    assert pbody["year"] == prev_year
    assert pbody["month_from"] == 1
    assert pbody["month_to"] == 2
    assert pbody["sum_gross"] == "100000.00"
    assert pbody["sum_forskuddstrekk"] == "30000.00"
    assert pbody["sum_aga"] == "14100.00"
    assert any("PDF-importen registrerer bekreftede" in w for w in pbody["warnings"])

    applied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=false&save_reconciliation=true",
        files={"file": ("amelding.pdf", pdf_bytes, "application/pdf")},
    )
    assert applied.status_code == 200, applied.text
    abody = applied.json()
    assert abody["source"] == "pdf"
    assert abody["settings_updated"] is True
    assert abody["reconciliation_id"] is not None

    # Confirmed past months from the PDF are recorded as annet_program.
    ov = client.get(f"/api/v1/companies/{cid}/amelding", params={"year": prev_year}).json()
    marked_months = sorted(
        (s["year"], s["month"]) for s in ov["submissions"] if s["status"] == "annet_program"
    )
    assert marked_months == [(prev_year, 1), (prev_year, 2)]

    # 3. Company isolation: PDF for a different orgnr is refused with 422.
    wrong_org_pdf = _make_text_pdf(
        [
            "Skatteetaten A-melding (A03)",
            f"Opplysningspliktig: {OTHER_ORGNR}",
            f"Periode: {prev_year}-01",
            "Sum forskuddstrekk: 10 000,00",
        ]
    )
    bad_org = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=true",
        files={"file": ("other.pdf", wrong_org_pdf, "application/pdf")},
    )
    assert bad_org.status_code == 422, bad_org.text
    assert bad_org.json()["code"] == "invalid_amelding_data"

    # 4. Non-A-melding PDF is refused with 422 (and translated in English).
    random_pdf = _make_text_pdf(["Hello world", "Not a tax document at all"])
    bad_doc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=true",
        headers={"Accept-Language": "en"},
        files={"file": ("invoice.pdf", random_pdf, "application/pdf")},
    )
    assert bad_doc.status_code == 422, bad_doc.text
    assert "does not appear to be an A-melding" in bad_doc.json()["detail"]
