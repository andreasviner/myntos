"""A write with an ``Idempotency-Key`` never waits: not for its background tasks, nor for itself."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.background import BackgroundTask
from starlette.responses import JSONResponse, StreamingResponse
from starlette.types import Message, Receive, Scope, Send

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import idempotency
from myntos.auth.idempotency import IdempotencyMiddleware, PendingIdempotency
from myntos.core.clock import as_utc, utc_now
from myntos.domain.identity.models import IdempotencyRecord, UserSession
from tests.conftest import register, write
from tests.test_cashflow_api import create_company

Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
def sessions(client: TestClient) -> Sessions:
    app: FastAPI = client.app  # type: ignore[assignment]
    factory: Sessions = app.dependency_overrides[get_import_sessions]()
    return factory


async def _claimed(sessions: Sessions) -> PendingIdempotency:
    now = utc_now()
    async with sessions() as db:
        row = IdempotencyRecord(
            actor_key="user:1",
            company_scope=1,
            method="POST",
            path="/api/v1/_test_background",
            idempotency_key="background-1",
            request_hash="a" * 64,
            state="in_progress",
            created_at=now,
            expires_at=now + timedelta(hours=1),
        )
        db.add(row)
        await db.commit()
        return PendingIdempotency(record_id=row.id, sessions=sessions)


async def _stored(sessions: Sessions, pending: PendingIdempotency) -> IdempotencyRecord | None:
    async with sessions() as db:
        return await db.get(IdempotencyRecord, pending.record_id)


async def _run(
    pending: PendingIdempotency,
    response: Callable[[Scope, Receive, Send], Awaitable[None]],
    send: Send,
) -> None:
    async def route(scope: Scope, receive: Receive, inner_send: Send) -> None:
        scope.setdefault("state", {})["idempotency_pending"] = pending
        await response(scope, receive, inner_send)

    async def receive() -> Message:
        await asyncio.Event().wait()
        raise AssertionError("never read")

    scope: Scope = {"type": "http", "method": "POST", "path": "/", "headers": []}
    await IdempotencyMiddleware(route)(scope, receive, send)


async def test_the_answer_is_sent_and_stored_before_the_background_work(sessions: Sessions) -> None:
    pending = await _claimed(sessions)
    sent: list[Message] = []
    seen_by_the_work: list[tuple[int, str]] = []

    async def capture(message: Message) -> None:
        sent.append(message)

    async def work() -> None:
        row = await _stored(sessions, pending)
        assert row is not None
        seen_by_the_work.append((len(sent), row.state))

    await _run(pending, JSONResponse({"id": 7}, 202, background=BackgroundTask(work)), capture)

    assert seen_by_the_work == [(2, "completed")]
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    assert sent[1]["body"] == b'{"id":7}'
    row = await _stored(sessions, pending)
    assert row is not None and (row.status_code, row.response_body) == (202, b'{"id":7}')


async def test_failing_background_work_keeps_the_stored_answer(sessions: Sessions) -> None:
    """The write has happened: deleting the claim would let a retry run it again."""
    pending = await _claimed(sessions)

    async def capture(message: Message) -> None:
        del message

    async def work() -> None:
        raise RuntimeError("the background work failed")

    with pytest.raises(RuntimeError, match="background work failed"):
        await _run(pending, JSONResponse({}, 201, background=BackgroundTask(work)), capture)

    row = await _stored(sessions, pending)
    assert row is not None and row.state == "completed"


async def test_a_lost_connection_while_answering_keeps_the_stored_answer(
    sessions: Sessions,
) -> None:
    pending = await _claimed(sessions)

    async def broken(message: Message) -> None:
        del message
        raise OSError("connection lost")

    with pytest.raises(OSError, match="connection lost"):
        await _run(pending, JSONResponse({}, 201), broken)

    row = await _stored(sessions, pending)
    assert row is not None and row.state == "completed"


async def test_error_and_oversized_answers_release_the_key(
    sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(idempotency, "MAX_CACHED_BODY_BYTES", 8)

    async def pieces() -> object:
        for piece in (b"12345", b"67890", b"end"):
            yield piece

    for response, body in (
        (JSONResponse({"code": "no"}, 422), b'{"code":"no"}'),
        (StreamingResponse(pieces(), 200), b"1234567890end"),  # type: ignore[arg-type]
    ):
        pending = await _claimed(sessions)
        sent: list[Message] = []

        async def capture(message: Message, into: list[Message] = sent) -> None:
            into.append(message)

        await _run(pending, response, capture)
        assert b"".join(m.get("body", b"") for m in sent) == body
        assert sum(m["type"] == "http.response.start" for m in sent) == 1
        assert await _stored(sessions, pending) is None


def test_a_write_that_also_marks_the_session_as_seen_is_not_refused(
    client: TestClient, sessions: Sessions
) -> None:
    """Once a minute a request notes that the session is in use.

    Left uncommitted, that note held a lock while the key was claimed in a
    session of its own: on SQLite the request waited for itself and answered
    500, and on Postgres other requests from the same person waited for it.
    """
    company = create_company(client, register(client)["memberships"][0]["organization_id"])
    earlier = utc_now() - timedelta(minutes=2)

    async def seen(at: datetime | None = None) -> datetime:
        async with sessions() as db:
            row = (await db.scalars(select(UserSession))).one()
            if at is not None:
                row.last_seen_at = at
                await db.commit()
            return as_utc(row.last_seen_at)

    assert client.portal is not None
    client.portal.call(seen, earlier)

    answer = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/parties",
        headers={"Idempotency-Key": "first-in-a-minute"},
        json={"party_type": "kunde", "name": "Nordlys Kraft AS"},
    )

    assert answer.status_code == 201, answer.text
    assert client.portal.call(seen) > earlier
