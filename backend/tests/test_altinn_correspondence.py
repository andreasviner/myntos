"""Tests for the Altinn 3 Correspondence API v1 client and token-exchange scope caching."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest

from myntos.core.config import Settings
from myntos.integrations.altinn import correspondence
from myntos.integrations.altinn import tokens as tokens_module
from myntos.integrations.altinn.correspondence import (
    SCOPE_READ,
    TOLL_DEKLARASJONSOVERSIKT_RESOURCE,
    CorrespondenceError,
    altinn_inbox_url,
    download_attachment,
    get_correspondence_overview,
    list_correspondences,
    orgnr_on_behalf_of,
    parse_uuid,
    recipient_matches_orgnr,
)
from myntos.integrations.altinn.tokens import INSTANCE_SCOPES, MachineTokenSource

ORGNR = "987654325"
OTHER_ORGNR = "915933149"
CORR_ID_1 = "11111111-2222-3333-4444-555555555555"
CORR_ID_2 = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
ATT_ID_1 = "99999999-8888-7777-6666-555555555555"


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "altinn_platform_base_url": "https://platform.tt02.altinn.no",
    }
    values.update(overrides)
    return Settings(**values)


def _transport(handler: Any) -> Any:
    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _jwt(*, minutes: int = 5, tag: str = "a") -> str:
    expires_at = datetime.now(UTC) + timedelta(minutes=minutes)
    return jwt.encode({"exp": int(expires_at.timestamp()), "tag": tag}, "x" * 32)


# --- Pure security & formatting helpers -----------------------------------------


def test_parse_uuid_accepts_canonical_and_rejects_injection() -> None:
    assert parse_uuid(CORR_ID_1.upper()) == CORR_ID_1
    assert parse_uuid(f"  {CORR_ID_1}  ") == CORR_ID_1

    for bad in (
        "",
        "not-a-uuid",
        "../other",
        f"{CORR_ID_1}/../../admin",
        f"{CORR_ID_1}?foo=bar",
        f"{CORR_ID_1}#frag",
        CORR_ID_1.replace("-", ""),  # non-canonical 32-char hex
        "{" + CORR_ID_1 + "}",
    ):
        with pytest.raises(CorrespondenceError) as exc_info:
            parse_uuid(bad)
        assert exc_info.value.code == "invalid_uuid"


def test_orgnr_on_behalf_of_prefixes_iso6523_and_rejects_invalid() -> None:
    assert orgnr_on_behalf_of("987654325") == "0192:987654325"
    assert orgnr_on_behalf_of("987 654 325") == "0192:987654325"
    assert orgnr_on_behalf_of("0192:987654325") == "0192:987654325"

    for bad in ("", "12345", "9876543250", "98765432a", "987654325&x=1"):
        with pytest.raises(CorrespondenceError) as exc_info:
            orgnr_on_behalf_of(bad)
        assert exc_info.value.code == "invalid_orgnr"


def test_recipient_matches_orgnr_handles_prefixes_and_detects_mismatch() -> None:
    assert recipient_matches_orgnr(f"0192:{ORGNR}", ORGNR) is True
    assert recipient_matches_orgnr(f"urn:altinn:organization:identifier-no:{ORGNR}", ORGNR) is True
    assert recipient_matches_orgnr(f"URN:ALTINN:ORGANIZATION:IDENTIFIER-NO:{ORGNR}", ORGNR) is True
    assert recipient_matches_orgnr(ORGNR, ORGNR) is True

    assert recipient_matches_orgnr(f"0192:{OTHER_ORGNR}", ORGNR) is False
    assert (
        recipient_matches_orgnr(f"urn:altinn:organization:identifier-no:{OTHER_ORGNR}", ORGNR)
        is False
    )
    assert recipient_matches_orgnr("", ORGNR) is False
    assert recipient_matches_orgnr(f"0192:{ORGNR}0", ORGNR) is False
    assert recipient_matches_orgnr("urn:altinn:person:identifier-no:01015450301", ORGNR) is False


def test_altinn_inbox_url_follows_platform_host() -> None:
    assert altinn_inbox_url(_settings(altinn_platform_base_url="https://platform.altinn.no")) == (
        "https://af.altinn.no/inbox"
    )
    assert (
        altinn_inbox_url(_settings(altinn_platform_base_url="https://platform.tt02.altinn.no"))
        == "https://af.tt02.altinn.no/inbox"
    )


# --- list_correspondences -------------------------------------------------------


async def test_list_correspondences_sends_recipient_role_iso_prefix_and_no_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["params"] = dict(request.url.params)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"ids": [CORR_ID_1.upper(), CORR_ID_2, CORR_ID_1]})

    monkeypatch.setattr(correspondence, "_client", _transport(handler))

    ids = await list_correspondences(
        "exchanged-altinn-jwt",
        orgnr=ORGNR,
        from_dt=datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC),
        to_dt=datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC),
        settings=_settings(),
    )

    assert ids == (CORR_ID_1, CORR_ID_2)
    assert seen["method"] == "GET"
    assert seen["path"] == "/correspondence/api/v1/correspondence"
    assert seen["auth"] == "Bearer exchanged-altinn-jwt"
    assert seen["params"] == {
        "resourceId": TOLL_DEKLARASJONSOVERSIKT_RESOURCE,
        "role": "Recipient",
        "onBehalfOf": f"0192:{ORGNR}",
        "from": "2026-01-01T00:00:00Z",
        "to": "2026-12-31T23:59:59Z",
    }
    assert "status" not in seen["params"]


@pytest.mark.parametrize("status_code", [401, 403, 500])
async def test_list_correspondences_handles_http_errors_without_leaking_secrets(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    status_code: int,
) -> None:
    secret_token = "super-secret-altinn-jwt-token"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, text="sensitive upstream detail")

    monkeypatch.setattr(correspondence, "_client", _transport(handler))
    with (
        caplog.at_level(logging.WARNING, logger="myntos.integrations.altinn.correspondence"),
        pytest.raises(CorrespondenceError) as exc_info,
    ):
        await list_correspondences(secret_token, orgnr=ORGNR, settings=_settings())

    assert exc_info.value.status_code == status_code
    for record in caplog.records:
        rendered = record.getMessage()
        assert secret_token not in rendered
        assert ORGNR not in rendered
        assert "sensitive upstream detail" not in rendered


# --- get_correspondence_overview ------------------------------------------------


async def test_get_correspondence_overview_uses_exact_path_without_overview_suffix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return httpx.Response(
            200,
            json={
                "correspondenceId": CORR_ID_1,
                "resourceId": TOLL_DEKLARASJONSOVERSIKT_RESOURCE,
                "recipient": f"0192:{ORGNR}",
                "messageSender": "Tolletaten",
                "sendersReference": "TVINN-2026-01",
                "created": "2026-02-01T06:00:00Z",
                "published": "2026-02-01T06:05:00Z",
                "status": "Published",
                "content": {
                    "messageTitle": "Deklarasjonsoversikt januar 2026",
                    "messageSummary": "Månedlig oversikt over fortollinger",
                    "attachments": [
                        {
                            "id": ATT_ID_1,
                            "fileName": "deklarasjonsoversikt-2026-01.xml",
                            "displayName": "Deklarasjonsoversikt XML",
                            "dataType": "application/xml",
                            "status": "Published",
                            "isEncrypted": False,
                            "checksum": "abc123",
                            "sendersReference": "att-ref-1",
                        }
                    ],
                },
            },
        )

    monkeypatch.setattr(correspondence, "_client", _transport(handler))
    overview = await get_correspondence_overview(
        "exchanged-altinn-jwt",
        correspondence_id=CORR_ID_1,
        settings=_settings(),
    )

    # Strictly GET /{id} without /overview and never markasread/confirm.
    assert seen == [("GET", f"/correspondence/api/v1/correspondence/{CORR_ID_1}")]
    assert overview is not None
    assert overview.correspondence_id == CORR_ID_1
    assert overview.resource_id == TOLL_DEKLARASJONSOVERSIKT_RESOURCE
    assert overview.recipient == f"0192:{ORGNR}"
    assert recipient_matches_orgnr(overview.recipient, ORGNR) is True
    assert overview.message_sender == "Tolletaten"
    assert overview.message_title == "Deklarasjonsoversikt januar 2026"
    assert overview.status == "Published"
    assert len(overview.attachments) == 1
    att = overview.attachments[0]
    assert att.id == ATT_ID_1
    assert att.file_name == "deklarasjonsoversikt-2026-01.xml"
    assert att.is_encrypted is False
    assert att.checksum == "abc123"


async def test_get_correspondence_overview_returns_none_on_404_and_rejects_uuid_injection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(404)

    monkeypatch.setattr(correspondence, "_client", _transport(handler))

    with pytest.raises(CorrespondenceError) as exc_info:
        await get_correspondence_overview(
            "token",
            correspondence_id=f"{CORR_ID_1}/../secret",
            settings=_settings(),
        )
    assert exc_info.value.code == "invalid_uuid"
    assert called is False

    missing = await get_correspondence_overview(
        "token",
        correspondence_id=CORR_ID_1,
        settings=_settings(),
    )
    assert missing is None
    assert called is True


async def test_get_correspondence_overview_raises_on_401_and_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for code in (401, 500):
        monkeypatch.setattr(
            correspondence,
            "_client",
            _transport(lambda _req, status=code: httpx.Response(status)),
        )
        with pytest.raises(CorrespondenceError) as exc_info:
            await get_correspondence_overview(
                "token", correspondence_id=CORR_ID_1, settings=_settings()
            )
        assert exc_info.value.status_code == code


# --- download_attachment --------------------------------------------------------


async def test_download_attachment_streams_bytes_and_enforces_size_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_paths: list[str] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        return httpx.Response(200, content=b"<Deklarasjonsoversikt/>")

    monkeypatch.setattr(correspondence, "_client", _transport(ok_handler))
    payload = await download_attachment(
        "token",
        correspondence_id=CORR_ID_1,
        attachment_id=ATT_ID_1,
        settings=_settings(),
    )
    assert payload == b"<Deklarasjonsoversikt/>"
    assert seen_paths == [
        f"/correspondence/api/v1/correspondence/{CORR_ID_1}/attachment/{ATT_ID_1}/download"
    ]

    # Rejects oversized Content-Length header
    monkeypatch.setattr(
        correspondence,
        "_client",
        _transport(
            lambda _req: httpx.Response(
                200,
                headers={"Content-Length": str(20 * 1024 * 1024)},
                content=b"x" * 100,
            )
        ),
    )
    with pytest.raises(CorrespondenceError) as exc_header:
        await download_attachment(
            "token",
            correspondence_id=CORR_ID_1,
            attachment_id=ATT_ID_1,
            settings=_settings(),
        )
    assert exc_header.value.code == "attachment_too_large"

    # Rejects oversized streamed body even when Content-Length is absent
    monkeypatch.setattr(
        correspondence,
        "_client",
        _transport(lambda _req: httpx.Response(200, content=b"A" * 2048)),
    )
    with pytest.raises(CorrespondenceError) as exc_stream:
        await download_attachment(
            "token",
            correspondence_id=CORR_ID_1,
            attachment_id=ATT_ID_1,
            settings=_settings(),
            max_bytes=1024,
        )
    assert exc_stream.value.code == "attachment_too_large"


async def test_download_attachment_rejects_uuid_injection_and_handles_http_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500)

    monkeypatch.setattr(correspondence, "_client", _transport(handler))

    with pytest.raises(CorrespondenceError) as exc_bad_att:
        await download_attachment(
            "token",
            correspondence_id=CORR_ID_1,
            attachment_id="../../etc/passwd",
            settings=_settings(),
        )
    assert exc_bad_att.value.code == "invalid_uuid"
    assert called is False

    with pytest.raises(CorrespondenceError) as exc_500:
        await download_attachment(
            "token",
            correspondence_id=CORR_ID_1,
            attachment_id=ATT_ID_1,
            settings=_settings(),
        )
    assert exc_500.value.status_code == 500


# --- MachineTokenSource scope caching for Correspondence ------------------------


async def test_machine_token_source_caches_correspondence_scope_separately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mp_requests: list[tuple[tuple[str, ...], str | None, str | None]] = []

    class FakeTokenProvider:
        async def get_access_token(
            self,
            scopes: tuple[str, ...],
            *,
            consumer_org: str | None = None,
            systemuser_org: str | None = None,
            external_ref: str | None = None,
        ) -> str:
            mp_requests.append((tuple(scopes), systemuser_org, external_ref))
            return f"mp-{len(mp_requests)}"

    exchange_calls: list[str] = []

    def exchange_handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        exchange_calls.append(auth)
        return httpx.Response(200, text=f'"{_jwt(tag=str(len(exchange_calls)))}"')

    monkeypatch.setattr(tokens_module, "_client", _transport(exchange_handler))
    source = MachineTokenSource(token_provider=FakeTokenProvider())  # type: ignore[arg-type]

    t_corr_1 = await source.get_token(
        scopes=(SCOPE_READ,),
        systemuser_org=ORGNR,
        external_ref="myntos-1-abc",
    )
    # Second call with identical scope + company hits cache (no extra exchange).
    t_corr_1_again = await source.get_token(
        scopes=(SCOPE_READ,),
        systemuser_org=ORGNR,
        external_ref="myntos-1-abc",
    )
    assert t_corr_1 == t_corr_1_again
    assert len(exchange_calls) == 1

    # Different scope (INSTANCE_SCOPES) for the same company gets a separate token.
    t_inst = await source.get_token(
        scopes=INSTANCE_SCOPES,
        systemuser_org=ORGNR,
        external_ref="myntos-1-abc",
    )
    assert t_inst != t_corr_1
    assert len(exchange_calls) == 2

    # Same Correspondence scope for a different company gets its own isolated token.
    t_corr_other = await source.get_token(
        scopes=(SCOPE_READ,),
        systemuser_org=OTHER_ORGNR,
        external_ref="myntos-2-xyz",
    )
    assert t_corr_other != t_corr_1
    assert len(exchange_calls) == 3
    assert mp_requests == [
        ((SCOPE_READ,), ORGNR, "myntos-1-abc"),
        (tuple(sorted(INSTANCE_SCOPES)), ORGNR, "myntos-1-abc"),
        ((SCOPE_READ,), OTHER_ORGNR, "myntos-2-xyz"),
    ]
