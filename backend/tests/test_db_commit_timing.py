"""Regression tests for database commit timing (function-scoped ``DbSession``).

``DbSession`` binds ``get_session`` with ``scope="function"`` so SQLAlchemy
commits the request transaction *before* FastAPI transmits the HTTP response.
If the commit fails (deadlock, deferred constraint, dropped connection), the
caller must receive HTTP 500 rather than a misleading 200/201 for data that
never persisted.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import get_session
from tests.conftest import register, write


def test_commit_failure_returns_500_not_201(client: TestClient) -> None:
    """When ``session.commit()`` fails on a write route, the client must get 500, not 201."""
    session = register(client, "commit-fail@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000012",
            "name": "Commit Test AS",
            "first_financial_year": 2026,
        },
    ).json()
    cid = company["id"]

    original_override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    fail_next_commit = {"armed": False}

    async def failing_on_write_session() -> AsyncIterator[AsyncSession]:
        async for db in original_override():
            real_commit = db.commit

            async def _maybe_fail_commit(
                *args: Any, _orig: Any = real_commit, **kwargs: Any
            ) -> Any:
                if fail_next_commit["armed"]:
                    fail_next_commit["armed"] = False
                    raise OperationalError("COMMIT", {}, Exception("simulated commit failure"))
                return await _orig(*args, **kwargs)

            db.commit = _maybe_fail_commit
            yield db

    client.app.dependency_overrides[get_session] = failing_on_write_session  # type: ignore[attr-defined]
    try:
        # Use a TestClient instance that turns unhandled server errors into 500 responses.
        no_raise_client = TestClient(
            client.app,
            raise_server_exceptions=False,
            cookies=dict(client.cookies),
        )
        fail_next_commit["armed"] = True
        resp = write(
            no_raise_client,
            "POST",
            f"/api/v1/companies/{cid}/parties",
            json={"name": "Spøkelseskunde AS", "party_type": "kunde"},
        )
        assert resp.status_code == 500, (
            f"Expected 500 when DB commit fails, got {resp.status_code}: {resp.text[:200]}"
        )
    finally:
        client.app.dependency_overrides[get_session] = original_override  # type: ignore[attr-defined]

    # Confirm the rolled-back party was never persisted.
    parties = client.get(f"/api/v1/companies/{cid}/parties").json()
    rows = parties if isinstance(parties, list) else parties.get("items", [])
    names = [p["name"] for p in rows]
    assert "Spøkelseskunde AS" not in names
