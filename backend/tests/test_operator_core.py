"""Standalone core tests for the operator's page (``/api/v1/drift/*``).

Verifies that a self-hosted Myntos deployment without optional plugins
(such as ``myntos-ki``) can read and resolve server errors, manage feedback
statuses, and read aggregate deployment statistics behind ``OPERATOR_KEY_SHA256``.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from myntos.auth.operator import new_key
from myntos.core.config import Settings, get_settings
from tests.conftest import register, write

FEEDBACK = "/api/v1/drift/tilbakemeldinger"
ERRORS = "/api/v1/drift/feil"
STATS = "/api/v1/drift/statistikk"


@pytest.fixture
def operator_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key, digest = new_key()
    monkeypatch.setenv("OPERATOR_KEY_SHA256", digest)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _as(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def test_core_drift_routes_stay_off_without_operator_key(client: TestClient) -> None:
    for path in (FEEDBACK, ERRORS, STATS):
        resp = client.get(path)
        assert resp.status_code == 404
        assert resp.json()["code"] == "operator_page_off"


def test_core_drift_rejects_wrong_key_and_user_sessions(
    client: TestClient, operator_key: str
) -> None:
    assert client.get(STATS).status_code == 401
    assert client.get(STATS, headers=_as("myntos_op_" + "A" * 43)).status_code == 401

    register(client, "drift-core-user@example.no", full_name="Regular User")
    assert client.get(ERRORS).status_code == 401
    assert client.get(ERRORS).json()["code"] == "not_the_operator"


def test_core_drift_stats_work_standalone_without_plugins(
    client: TestClient, operator_key: str
) -> None:
    session = register(client, "drift-core-stats@example.no", full_name="Self Host")
    org_id: int = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "910000004", "name": "Selvhost AS"},
    )
    assert created.status_code == 201, created.text

    resp = client.get(STATS, headers=_as(operator_key))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["companies"]["active"] == 1
    assert body["companies"]["users"] == 1
    assert body["tiers"] == [{"code": "free", "name": "Gratis", "companies": 1, "canceling": 0}]
    assert body["ki_analyse"]["tokens_total"] == 0
    assert body["ki_analyse"]["dyp_reports"] == 0
    assert "Selvhost AS" not in resp.text
    assert "910000004" not in resp.text


def test_core_drift_feedback_status_and_error_listing(
    client: TestClient, operator_key: str
) -> None:
    sent = write(
        client,
        "POST",
        "/api/v1/tilbakemeldinger",
        json={"kind": "bug", "text": "En testmelding fra selvhostet drift."},
    )
    assert sent.status_code == 201, sent.text

    items = client.get(FEEDBACK, headers=_as(operator_key))
    assert items.status_code == 200
    assert len(items.json()) == 1
    number = items.json()[0]["number"]

    updated = client.put(
        f"{FEEDBACK}/{number}/status",
        json={"status": "done"},
        headers=_as(operator_key),
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "done"

    errors = client.get(ERRORS, headers=_as(operator_key))
    assert errors.status_code == 200
    assert isinstance(errors.json(), list)

    assert Settings(operator_key_sha256="").operator_key_digest is None
