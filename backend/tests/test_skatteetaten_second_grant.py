"""Tests for Altinn Dialogporten, the third of the APIs from the second grant round.

The other two have their own files: ``test_skatteetaten_krav.py`` and
``test_skatteetaten_frister.py``. All upstream HTTP calls use
``httpx.MockTransport`` and stubbed Maskinporten token providers. Zero real
network requests are ever made.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.integrations.altinn import dialogporten
from tests._skatteetaten_stub import ORGNR, SIBLING_ORGNR, configure_env, create_company
from tests.conftest import agent_header, insert_system_user


def test_dialogporten_list_detail_filters_party_mismatch_and_sanitizes_urls(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = configure_env(monkeypatch, platform_url="https://platform.altinn.no")
    company = create_company(client)
    cid = company["id"]
    insert_system_user(client, cid, external_ref="myntos-dp-ref")

    own_id = str(uuid.uuid4())
    other_org_id = str(uuid.uuid4())
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.url.path == "/dialogporten/api/v1/enduser/dialogs":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": own_id,
                            "org": "skd",
                            "serviceResource": (
                                "urn:altinn:resource:app_skd_formueinntekt-skattemelding-v2"
                            ),
                            "party": f"urn:altinn:organization:identifier-no:{ORGNR}",
                            "status": "New",
                            "createdAt": "2026-11-01T09:00:00Z",
                            "updatedAt": "2026-11-02T10:30:00Z",
                            "hasUnopenedContent": True,
                            "fromServiceOwnerTransmissionsCount": 2,
                            "content": {
                                "title": {
                                    "value": [
                                        {"languageCode": "en", "value": "Tax settlement 2025"},
                                        {"languageCode": "nb", "value": "Skatteoppgjør 2025"},
                                    ]
                                },
                                "summary": {
                                    "value": [
                                        {
                                            "languageCode": "nb",
                                            "value": "Skatteoppgjøret for 2025 er klart.",
                                        }
                                    ]
                                },
                            },
                        },
                        {
                            # Defense-in-depth: another company's party must be dropped!
                            "id": other_org_id,
                            "org": "skd",
                            "serviceResource": "urn:altinn:resource:ske-frister",
                            "party": f"urn:altinn:organization:identifier-no:{SIBLING_ORGNR}",
                            "status": "Completed",
                            "content": {
                                "title": {"value": [{"languageCode": "nb", "value": "Leaked"}]}
                            },
                        },
                    ],
                    "hasNextPage": True,
                    "continuationToken": "next-cursor-123",
                },
            )
        if request.url.path == f"/dialogporten/api/v1/enduser/dialogs/{own_id}":
            return httpx.Response(
                200,
                json={
                    "id": own_id,
                    "org": "skd",
                    "serviceResource": "urn:altinn:resource:app_skd_formueinntekt-skattemelding-v2",
                    "party": f"urn:altinn:organization:identifier-no:{ORGNR}",
                    "status": "New",
                    "hasUnopenedContent": True,
                    "content": {
                        "title": {"value": [{"languageCode": "nb", "value": "Skatteoppgjør 2025"}]},
                        "summary": {
                            "value": [
                                {
                                    "languageCode": "nb",
                                    "value": "Skatteoppgjøret for 2025 er klart.",
                                }
                            ]
                        },
                        "additionalInfo": {
                            "value": [{"languageCode": "nb", "value": "Se vedlagt oppgjør."}]
                        },
                    },
                    "transmissions": [
                        {
                            "id": str(uuid.uuid4()),
                            "type": "Information",
                            "createdAt": "2026-11-01T09:00:05Z",
                            "sender": {"actorType": "ServiceOwner", "actorName": "Skatteetaten"},
                            "content": {
                                "title": {"value": [{"languageCode": "nb", "value": "Vedtak"}]},
                                "summary": {
                                    "value": [{"languageCode": "nb", "value": "Til gode 4 500 kr."}]
                                },
                            },
                            "attachments": [
                                {
                                    "id": "att-1",
                                    "displayName": [
                                        {"languageCode": "nb", "value": "Skatteoppgjor.pdf"}
                                    ],
                                    "urls": [
                                        {
                                            "url": "javascript:alert(1)",
                                            "mediaType": "application/pdf",
                                            "consumerType": "Gui",
                                        },
                                        {
                                            "url": "https://api.skatteetaten.no/dok/oppgjor.pdf",
                                            "mediaType": "application/pdf",
                                            "consumerType": "Api",
                                        },
                                    ],
                                }
                            ],
                        }
                    ],
                    "guiActions": [
                        {
                            "id": "act-safe",
                            "action": "read",
                            "url": "https://skatt.skatteetaten.no/skatteoppgjor",
                            "priority": "Primary",
                            "title": [{"languageCode": "nb", "value": "Åpne hos Skatteetaten"}],
                        },
                        {
                            "id": "act-unsafe",
                            "action": "read",
                            "url": "javascript:alert(2)",
                            "priority": "Secondary",
                            "title": [{"languageCode": "nb", "value": "Bad link"}],
                        },
                    ],
                    "attachments": [],
                },
            )
        if request.url.path == f"/dialogporten/api/v1/enduser/dialogs/{other_org_id}":
            return httpx.Response(
                200,
                json={
                    "id": other_org_id,
                    "org": "skd",
                    "serviceResource": "urn:altinn:resource:ske-frister",
                    "party": f"urn:altinn:organization:identifier-no:{SIBLING_ORGNR}",
                    "status": "Completed",
                    "content": {"title": {"value": [{"languageCode": "nb", "value": "Secret"}]}},
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        dialogporten,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    listed = client.get(
        f"/api/v1/companies/{cid}/altinn/dialoger",
        params={"org": "skd", "status": "New", "sok": "skatteoppgjør"},
    )
    assert listed.status_code == 200, listed.text
    list_body = listed.json()
    assert list_body["tilgjengelig"] is True
    assert list_body["altinn_innboks_url"] == "https://af.altinn.no"
    assert list_body["has_next_page"] is True
    assert list_body["continuation_token"] == "next-cursor-123"
    # Only the company's own dialog survived party filtering!
    assert len(list_body["items"]) == 1
    item = list_body["items"][0]
    assert item["dialog_id"] == own_id
    assert item["title"] == "Skatteoppgjør 2025"
    assert item["sender_name"] == "Skatteetaten"
    assert item["is_unread"] is True
    assert item["altinn_url"] == f"https://af.altinn.no/inbox/{own_id}"

    assert provider.calls[0] == {
        "scopes": [dialogporten.SCOPE],
        "consumer_org": None,
        "systemuser_org": ORGNR,
        "external_ref": "myntos-dp-ref",
    }
    assert seen_requests[0].url.params["party"] == f"urn:altinn:organization:identifier-no:{ORGNR}"
    assert seen_requests[0].url.params["org"] == "skd"
    assert seen_requests[0].url.params["status"] == "New"

    # Detail fetch: safe URLs kept, javascript: URLs dropped.
    detail = client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{own_id}")
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert detail_body["additional_info"] == "Se vedlagt oppgjør."
    assert len(detail_body["transmissions"]) == 1
    assert detail_body["transmissions"][0]["attachments"][0]["url"] == (
        "https://api.skatteetaten.no/dok/oppgjor.pdf"
    )
    assert [act["title"] for act in detail_body["gui_actions"]] == ["Åpne hos Skatteetaten"]

    # Defense in depth: another company's dialog_id returns 404 even when upstream returns 200.
    wrong_party = client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{other_org_id}")
    assert wrong_party.status_code == 404
    assert wrong_party.json()["code"] == "dialog_not_found"

    # Path traversal / invalid UUID rejected BEFORE any upstream HTTP call.
    assert dialogporten.parse_dialog_uuid("../secret") is None
    assert dialogporten.parse_dialog_uuid("..%2Fsecret") is None
    count_before = len(seen_requests)
    for bad_id in ("not-a-uuid", "12345", "12345678-1234-1234-1234-12345678901x"):
        bad_resp = client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{bad_id}")
        assert bad_resp.status_code == 404
        assert bad_resp.json()["code"] == "dialog_not_found"
    traversal_resp = client.get(f"/api/v1/companies/{cid}/altinn/dialoger/..%2Fsecret")
    assert traversal_resp.status_code == 404
    assert len(seen_requests) == count_before

    # Agent key with read scope works on both list and detail.
    key_hdr = agent_header(client, cid, scopes=("read",))
    list_r = client.get(f"/api/v1/companies/{cid}/altinn/dialoger", headers=key_hdr)
    assert list_r.status_code == 200
    detail_r = client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{own_id}", headers=key_hdr)
    assert detail_r.status_code == 200


def test_dialogporten_unconfigured_missing_systemuser_and_upstream_errors(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = create_company(client)
    cid = company["id"]
    some_uuid = str(uuid.uuid4())

    # Unconfigured -> list returns 200 ikke_konfigurert, detail returns 404.
    unconf = client.get(f"/api/v1/companies/{cid}/altinn/dialoger")
    assert unconf.status_code == 200
    assert unconf.json()["tilgjengelig"] is False
    assert unconf.json()["status"] == "ikke_konfigurert"
    assert client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{some_uuid}").status_code == 404

    # Configured without systembruker -> mangler_systembruker, detail returns 404.
    configure_env(monkeypatch)
    no_su = client.get(f"/api/v1/companies/{cid}/altinn/dialoger")
    assert no_su.status_code == 200
    assert no_su.json()["status"] == "mangler_systembruker"
    assert client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{some_uuid}").status_code == 404

    # Approved systembruker + upstream 500 -> list returns 200 utilgjengelig, detail returns 502.
    insert_system_user(client, cid)
    monkeypatch.setattr(
        dialogporten,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(500, text="boom"))
        ),
    )
    err_list = client.get(f"/api/v1/companies/{cid}/altinn/dialoger")
    assert err_list.status_code == 200
    assert err_list.json()["status"] == "utilgjengelig"
    assert "boom" not in (err_list.json()["status_melding"] or "")

    err_detail = client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{some_uuid}")
    assert err_detail.status_code == 502
    assert err_detail.json()["code"] == "dialogporten_remote"
