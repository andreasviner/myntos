"""OpenAPI scope inspection and agent-key helpers shared across API tests."""

from __future__ import annotations

import functools
import re
from collections.abc import Sequence
from typing import Any

from fastapi.testclient import TestClient

from myntos.api.deps import (
    KEY_ALWAYS_APPROVE_EXTENSION,
    KEY_MOTTAK_MAIL_EXTENSION,
    KEY_PSD2_EXTENSION,
    KEY_SCOPE_EXTENSION,
    KEY_SEND_EXTENSION,
    get_mailer,
)
from myntos.main import create_app

# The frontend origin the tests pretend to be. Cookie-authenticated writes are
# checked against the CORS allow-list, so the two have to agree.
TEST_ORIGIN = "https://testserver"

ALL_SCOPES = ("read", "write", "post")


def write(client: TestClient, method: str, url: str, **kwargs: Any) -> Any:
    """A state-changing request carrying the ``Origin`` a browser would send.

    Cookie-authenticated writes are origin-checked, so every test write goes
    through here rather than remembering the header at each call site.
    """
    headers = {"Origin": TEST_ORIGIN, **kwargs.pop("headers", {})}
    return client.request(method, url, headers=headers, **kwargs)


_EMAIL_OTP_RE = re.compile(r"\b(\d{3})\s+(\d{3})\b")


def login_with_password(
    client: TestClient,
    email: str,
    password: str = "korrekt-hest-batteri-stift",  # noqa: S107
    *,
    issue_bearer_token: bool = False,
    headers: dict[str, str] | None = None,
) -> Any:
    """Sign in with email/password, automatically completing default email-OTP step 2."""
    payload: dict[str, Any] = {"email": email, "password": password}
    if issue_bearer_token:
        payload["issue_bearer_token"] = True
    req_kwargs: dict[str, Any] = {"json": payload}
    if headers is not None:
        req_kwargs["headers"] = headers
    response = write(client, "POST", "/api/v1/auth/login", **req_kwargs)
    if response.status_code != 200:
        return response
    body = response.json()
    if body.get("totp_required") is True and body.get("method") == "email":
        outbox = client.app.dependency_overrides[get_mailer]()  # type: ignore[attr-defined]
        code: str | None = None
        for mail in reversed(outbox.sent):
            if mail.to.lower() == email.lower():
                match = _EMAIL_OTP_RE.search(mail.text)
                if match is not None:
                    code = f"{match.group(1)}{match.group(2)}"
                    break
        assert code is not None, f"expected email OTP for {email} in test outbox"
        step2_payload: dict[str, Any] = {
            "challenge_token": body["challenge_token"],
            "code": code,
        }
        if issue_bearer_token:
            step2_payload["issue_bearer_token"] = True
        step2_kwargs: dict[str, Any] = {"json": step2_payload}
        if headers is not None:
            step2_kwargs["headers"] = headers
        return write(client, "POST", "/api/v1/auth/login/totp", **step2_kwargs)
    return response


@functools.cache
def app_openapi_schema() -> dict[str, Any]:
    """Build the flattened OpenAPI schema once per pytest worker process."""
    return create_app().openapi()


@functools.cache
def _declared_scopes() -> dict[tuple[str, str], str | None]:
    schema = app_openapi_schema()
    return {
        (method.upper(), path): operation.get(KEY_SCOPE_EXTENSION)
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
    }


@functools.cache
def _declared_sends() -> frozenset[tuple[str, str]]:
    schema = app_openapi_schema()
    return frozenset(
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        if operation.get(KEY_SEND_EXTENSION) is True
    )


def is_send(method: str, path: str) -> bool:
    """Whether a key's request to the route always waits for its person (``key_send``)."""
    return (method, path) in _declared_sends()


@functools.cache
def _declared_psd2() -> frozenset[tuple[str, str]]:
    schema = app_openapi_schema()
    return frozenset(
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        if operation.get(KEY_PSD2_EXTENSION) is True
    )


def is_psd2(method: str, path: str) -> bool:
    """Whether a key's request to the route waits on /godkjenning/ until PSD2 access is enabled."""
    return (method, path) in _declared_psd2()


@functools.cache
def _declared_mottak_mail() -> frozenset[tuple[str, str]]:
    schema = app_openapi_schema()
    return frozenset(
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        if operation.get(KEY_MOTTAK_MAIL_EXTENSION) is True
    )


def is_mottak_mail(method: str, path: str) -> bool:
    """Whether a key's read waits on /godkjenning/ until Mottatt email access is enabled."""
    return (method, path) in _declared_mottak_mail()


@functools.cache
def _declared_always_approve() -> frozenset[tuple[str, str]]:
    schema = app_openapi_schema()
    return frozenset(
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        if operation.get(KEY_ALWAYS_APPROVE_EXTENSION) is True
    )


def is_always_approve(method: str, path: str) -> bool:
    """Whether a key's write always waits for human approval (``always_approve=True``)."""
    return (method, path) in _declared_always_approve()


def waits_for_approval(method: str, path: str) -> bool:
    """Whether a default-settings agent key holds on /godkjenning/ before executing."""
    return (
        is_send(method, path)
        or is_always_approve(method, path)
        or is_psd2(method, path)
        or is_mottak_mail(method, path)
    )


def assert_key_refused(response: Any, method: str, path: str) -> None:
    """What a key is answered on a route it must not reach (rule 9).

    A route open to keys answers 404, exactly as it does a session: the id is
    not this key's to know about. A route closed to keys answers 403
    ``not_for_agent_keys`` before any id is looked at, which says nothing about
    whether the id exists. Never a 2xx, and never anything else.
    """
    if _declared_scopes()[(method, path)] in (None, "none"):
        assert response.status_code == 403, (
            f"{method} {path} answered {response.status_code} to a key: {response.text[:200]}"
        )
        assert response.json()["code"] == "not_for_agent_keys", response.text[:200]
    else:
        assert response.status_code == 404, (
            f"{method} {path} answered {response.status_code} to a key: {response.text[:200]}"
        )


def connection_key(
    client: TestClient,
    company_id: int,
    *,
    scopes: Sequence[str] = ALL_SCOPES,
    approval_scopes: Sequence[str] = (),
    name: str = "Testagent",
    psd2_read_allowed: bool = False,
    mottak_mail_read_allowed: bool = False,
) -> str:
    """Switch keys on for a company, as whoever is signed in, and make one.

    Returns the connection key the Tilgang page would show. Pass
    ``psd2_read_allowed=True`` or ``mottak_mail_read_allowed=True`` when a test
    explicitly exercises direct agent calls to PSD2 or Mottatt email routes
    (both are off by default on every new key).
    """
    switched = write(
        client, "PUT", f"/api/v1/companies/{company_id}/agent-access", json={"enabled": True}
    )
    assert switched.status_code == 200, switched.text
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": name, "scopes": list(scopes), "approval_scopes": list(approval_scopes)},
    )
    assert made.status_code == 201, made.text
    key_id = int(made.json()["key"]["id"])
    if psd2_read_allowed:
        enabled = write(
            client,
            "PUT",
            f"/api/v1/companies/{company_id}/agent-keys/{key_id}/psd2",
            json={"allowed": True},
        )
        assert enabled.status_code == 200, enabled.text
    if mottak_mail_read_allowed:
        enabled = write(
            client,
            "PUT",
            f"/api/v1/companies/{company_id}/agent-keys/{key_id}/mottak-epost",
            json={"allowed": True},
        )
        assert enabled.status_code == 200, enabled.text
    key: str = made.json()["connection_key"]
    return key


def agent_tokens(client: TestClient, key: str) -> dict[str, Any]:
    """Exchange a connection key, as an agent would, and return the answer."""
    response = client.post(
        "/api/v1/agent/token", json={"grant_type": "connection_key", "connection_key": key}
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def agent_header(
    client: TestClient,
    company_id: int,
    *,
    scopes: Sequence[str] = ALL_SCOPES,
    approval_scopes: Sequence[str] = (),
    psd2_read_allowed: bool = False,
    mottak_mail_read_allowed: bool = False,
) -> dict[str, str]:
    """An ``Authorization`` header for a fresh key on ``company_id``."""
    tokens = agent_tokens(
        client,
        connection_key(
            client,
            company_id,
            scopes=scopes,
            approval_scopes=approval_scopes,
            psd2_read_allowed=psd2_read_allowed,
            mottak_mail_read_allowed=mottak_mail_read_allowed,
        ),
    )
    return {"Authorization": f"Bearer {tokens['access_token']}"}
