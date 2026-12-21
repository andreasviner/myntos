"""Feedback from anybody, anonymous by default (docs/feedback.md).

What these hold: anybody can send, nobody is identified automatically, the
reference is the only way back, the caps count everybody together, there is no
public listing of what people wrote (operator-only on /drift/), and the request
leaves no line in the access log.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from myntos.api.v1.feedback import keep_out_of_the_access_log
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.core.mail import Delivery, Mail
from myntos.db import session as db_session
from myntos.domain.feedback import triage
from myntos.domain.feedback.models import Feedback
from tests.conftest import RecordingMailer, register, write

URL = "/api/v1/tilbakemeldinger"

BUG = {"kind": "bug", "text": "Knappen «Lagre» på fakturasiden gjør ingenting på mobil."}


def _send(client: TestClient, **fields: Any) -> Any:
    return write(client, "POST", URL, json={**BUG, **fields})


@pytest.fixture
def settings_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    """Set feedback settings for one test; the cache is cleared on the way in and out."""
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


@pytest.fixture
def operator(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Run the triage command against this test's database, as the operator would.

    The command builds its engine from ``DATABASE_URL`` through the module's
    cached engine, so both the setting and the cache are pointed here and put
    back afterwards.
    """
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(db_session, "_engine", None)
    monkeypatch.setattr(db_session, "_session_factory", None)
    get_settings.cache_clear()

    def run(*argv: str) -> int:
        db_session._engine = None
        db_session._session_factory = None
        return triage.main(list(argv))

    yield run
    get_settings.cache_clear()


def _sync(database_url: str) -> sa.Engine:
    return sa.create_engine(database_url.replace("+aiosqlite", ""))


# --- Anybody may send, and nobody is named -----------------------------------------


def test_anybody_can_send_feedback_without_signing_in(client: TestClient) -> None:
    sent = _send(client)

    assert sent.status_code == 201, sent.text
    body = sent.json()
    assert body["status"] == "new"
    assert len(body["reference"]) >= 20
    # The fragment, never the query: the reference reaches no server log.
    assert body["url"].endswith(f"/tilbakemelding/#ref={body['reference']}")


def test_the_table_has_no_column_that_could_name_the_sender() -> None:
    """No automatic identity column exists on the table. Adding one is a design change.

    ``contact_email`` is strictly optional and populated only when the sender
    voluntarily types an e-mail address in the form or API body, never read
    from a session, company, IP address or user agent. If this fails because a
    column was added on purpose, read docs/feedback.md first: everything the
    page and the personvernerklæring promise rests on this list.
    """
    assert {column.name for column in Feedback.__table__.columns} == {
        "id",
        "reference_hash",
        "kind",
        "source",
        "agent_name",
        "text",
        "page",
        "contact_email",
        "status",
        "reply",
        "screenshot_storage_key",
        "screenshot_content_type",
        "screenshot_byte_size",
        "created_at",
        "changed_at",
        "resolved_at",
    }
    assert not Feedback.__table__.foreign_keys


def test_a_signed_in_person_and_a_key_are_not_read(client: TestClient) -> None:
    """A session cookie and a bearer token are both sent along, and neither is looked at.

    A garbage access token would be a 401 on any route that asked who is
    calling, so a 201 here is the proof that this one does not.
    """
    register(client)

    signed_in = _send(client)
    with_token = _send(client, headers={"Authorization": "Bearer myntos_at_not-a-real-token"})

    assert signed_in.status_code == 201, signed_in.text
    assert with_token.status_code == 201, with_token.text
    # Even when signed in, contact_email stays null unless the sender typed one.
    assert client.get(f"{URL}/{signed_in.json()['reference']}").json()["contact_email"] is None


def test_optional_contact_email_is_stored_and_returned_to_sender_and_operator(
    client: TestClient, operator: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    sent = _send(client, contact_email="  Kari.Nordmann@Example.NO  ")
    assert sent.status_code == 201, sent.text
    reference = sent.json()["reference"]

    # Sender reads back the normalised email with their reference.
    item = client.get(f"{URL}/{reference}").json()
    assert item["contact_email"] == "Kari.Nordmann@example.no"

    # Blank email stays anonymous (None).
    blank = _send(client, contact_email="   ")
    assert blank.status_code == 201, blank.text
    assert client.get(f"{URL}/{blank.json()['reference']}").json()["contact_email"] is None

    # Triage CLI shows the voluntary contact address to the operator.
    assert operator("show", "1") == 0
    assert "Contact:  Kari.Nordmann@example.no" in capsys.readouterr().out


@pytest.mark.parametrize(
    "bad_email",
    ["ikke-en-epost", "demo1©example.eu", "a@b", "kari@", f"{'a' * 250}@example.no"],
)
def test_an_invalid_contact_email_is_refused(client: TestClient, bad_email: str) -> None:
    refused = _send(client, contact_email=bad_email)

    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_feedback"
    assert "e-postadresse" in refused.json()["detail"].lower()


def test_invalid_feedback_errors_keep_their_exact_reason_in_english(client: TestClient) -> None:
    """Every 422 invalid_feedback cause must translate accurately in English.

    Previously, ``_BY_CODE_EN["invalid_feedback"]`` mapped every unrecognized
    feedback validation error (including an invalid ``contact_email`` or an
    over-long text) to ``"Please enter a valid feedback message (minimum length
    required)."``.
    """
    en_headers = {"Accept-Language": "en-US,en;q=0.9"}

    bad_email = write(
        client,
        "POST",
        URL,
        json={**BUG, "contact_email": "demo1©example.eu"},
        headers=en_headers,
    )
    assert bad_email.status_code == 422
    assert bad_email.json()["code"] == "invalid_feedback"
    assert bad_email.json()["detail"] == "Enter a valid email address, or leave the field blank."

    long_email = write(
        client,
        "POST",
        URL,
        json={**BUG, "contact_email": f"{'a' * 250}@example.no"},
        headers=en_headers,
    )
    assert long_email.status_code == 422
    assert long_email.json()["detail"] == "The email address can be at most 254 characters."

    short_text = write(client, "POST", URL, json={**BUG, "text": "short"}, headers=en_headers)
    assert short_text.status_code == 422
    assert short_text.json()["detail"] == (
        "Write a bit more, at least 10 characters, so we understand what it is about."
    )

    long_text = write(client, "POST", URL, json={**BUG, "text": "x" * 5001}, headers=en_headers)
    assert long_text.status_code == 422
    assert long_text.json()["detail"] == (
        "The text can be at most 5000 characters. Split it up, or put the most important "
        "part first."
    )

    long_page = write(
        client, "POST", URL, json={**BUG, "page": "/" + "a" * 300}, headers=en_headers
    )
    assert long_page.status_code == 422
    assert long_page.json()["detail"] == "The page can be at most 300 characters."

    long_agent = write(
        client,
        "POST",
        URL,
        json={**BUG, "source": "agent", "agent_name": "a" * 81},
        headers=en_headers,
    )
    assert long_agent.status_code == 422
    assert long_agent.json()["detail"] == "The agent name can be at most 80 characters."

    # Explicit Norwegian header keeps Norwegian detail even alongside other languages.
    nb_bad_email = write(
        client,
        "POST",
        URL,
        json={**BUG, "contact_email": "demo1©example.eu"},
        headers={"Accept-Language": "nb"},
    )
    assert nb_bad_email.status_code == 422
    assert nb_bad_email.json()["detail"] == (
        "Skriv en gyldig e-postadresse, eller la feltet stå tomt."
    )


def test_an_agent_says_so_and_a_person_cannot_claim_a_program_name(
    client: TestClient, database_url: str
) -> None:
    agent = _send(client, source="agent", agent_name="Claude", page="POST /api/v1/x")
    person = _send(client, source="person", agent_name="Claude")

    read_agent = client.get(f"{URL}/{agent.json()['reference']}").json()
    assert read_agent["source"] == "agent"
    assert read_agent["page"] == "POST /api/v1/x"
    with _sync(database_url).connect() as db:
        names = db.execute(sa.text("select agent_name from feedback order by id")).scalars().all()
    assert names == ["Claude", None]
    assert person.status_code == 201


# --- The reference is the only way back --------------------------------------------


def test_the_sender_reads_it_back_with_the_reference(client: TestClient) -> None:
    reference = _send(client).json()["reference"]

    item = client.get(f"{URL}/{reference}")

    assert item.status_code == 200, item.text
    body = item.json()
    assert body["text"] == BUG["text"]
    assert body["kind"] == "bug"
    assert body["status"] == "new"
    assert body["reply"] is None


def test_only_the_digest_of_the_reference_is_stored(client: TestClient, database_url: str) -> None:
    reference = _send(client).json()["reference"]

    with _sync(database_url).connect() as db:
        stored = db.execute(sa.text("select reference_hash from feedback")).scalar_one()
    assert reference not in stored
    assert len(stored) == 64


def test_a_reference_nobody_was_given_is_not_found(client: TestClient) -> None:
    missing = client.get(f"{URL}/AAAAAAAAAAAAAAAAAAAA")

    assert missing.status_code == 404
    assert missing.json()["code"] == "feedback_not_found"


def test_the_sender_can_withdraw_what_they_sent(client: TestClient, database_url: str) -> None:
    reference = _send(client).json()["reference"]

    withdrawn = write(client, "DELETE", f"{URL}/{reference}")

    assert withdrawn.status_code == 204, withdrawn.text
    assert client.get(f"{URL}/{reference}").status_code == 404
    with _sync(database_url).connect() as db:
        assert db.execute(sa.text("select count(*) from feedback")).scalar_one() == 0


# --- What is accepted -----------------------------------------------------------------


@pytest.mark.parametrize("text", ["for kort", "  \n\t  ", "x" * 5001])
def test_a_text_that_is_too_short_or_too_long_is_refused(client: TestClient, text: str) -> None:
    refused = _send(client, text=text)

    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_feedback"


def test_control_characters_are_taken_out(client: TestClient) -> None:
    reference = _send(
        client, text="Linje én\r\nLinje to\x1b[31m rød\x00", page="/faktura/\n"
    ).json()["reference"]

    item = client.get(f"{URL}/{reference}").json()
    assert item["text"] == "Linje én\nLinje to[31m rød"
    assert item["page"] == "/faktura/"


def test_an_unknown_kind_is_refused(client: TestClient) -> None:
    assert _send(client, kind="complaint").status_code == 422


# --- The caps count everybody together ----------------------------------------------


def test_the_hours_cap_counts_everybody_together(
    client: TestClient, settings_env: pytest.MonkeyPatch
) -> None:
    settings_env.setenv("FEEDBACK_MAX_PER_HOUR", "2")
    get_settings.cache_clear()

    assert _send(client).status_code == 201
    assert _send(client, headers={"Authorization": "Bearer anybody-else"}).status_code == 201
    third = _send(client)

    assert third.status_code == 429, third.text
    assert third.json()["code"] == "feedback_busy"
    assert third.headers["Retry-After"] == "3600"


def test_too_much_unread_closes_the_box_until_the_operator_reads(
    client: TestClient, settings_env: pytest.MonkeyPatch, operator: Any
) -> None:
    settings_env.setenv("FEEDBACK_MAX_UNREAD", "1")
    get_settings.cache_clear()
    assert _send(client).status_code == 201

    full = _send(client)
    assert full.status_code == 503, full.text
    assert full.json()["code"] == "feedback_inbox_full"

    # Showing it is reading it, and the box opens again.
    assert operator("show", "1") == 0
    assert _send(client).status_code == 201


# --- The operator's half --------------------------------------------------------------


def test_the_reply_and_the_status_reach_the_sender(client: TestClient, operator: Any) -> None:
    reference = _send(client).json()["reference"]

    assert operator("reply", "1", "Takk, rettet i dag.") == 0
    assert operator("status", "1", "done") == 0

    item = client.get(f"{URL}/{reference}").json()
    assert item["reply"] == "Takk, rettet i dag."
    assert item["status"] == "done"
    assert item["changed_at"] is not None
    assert item["resolved_at"] is not None


def test_resolved_at_is_logged_on_done_preserved_on_reply_and_cleared_on_reopen(
    client: TestClient, database_url: str
) -> None:
    """``resolved_at`` tracks when a bug report is solved, independent of later replies."""
    from datetime import UTC, datetime

    from myntos.core.clock import as_utc
    from myntos.domain.feedback import service as fb_service
    from myntos.domain.feedback.models import FeedbackStatus

    reference = _send(client).json()["reference"]
    initial = client.get(f"{URL}/{reference}").json()
    assert initial["resolved_at"] is None

    t_read = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)
    t_done = datetime(2026, 12, 12, 12, 30, tzinfo=UTC)
    t_reply = datetime(2026, 12, 12, 14, 0, tzinfo=UTC)
    t_dup_done = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
    t_reopen = datetime(2026, 12, 12, 16, 0, tzinfo=UTC)
    t_done_again = datetime(2026, 12, 12, 18, 0, tzinfo=UTC)

    # Use domain service directly with deterministic timestamps.
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    async def _step(fn: Any) -> Feedback:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                row = await fb_service.get(db, 1)
                fn(row)
                await db.commit()
                return row
        finally:
            await engine.dispose()

    row = asyncio.run(_step(lambda r: fb_service.set_status(r, FeedbackStatus.READ, now=t_read)))
    assert row.resolved_at is None
    assert row.changed_at is not None and as_utc(row.changed_at) == t_read

    row = asyncio.run(_step(lambda r: fb_service.set_status(r, FeedbackStatus.DONE, now=t_done)))
    assert row.resolved_at is not None and as_utc(row.resolved_at) == t_done
    assert row.changed_at is not None and as_utc(row.changed_at) == t_done

    # Adding a reply after closing updates changed_at but keeps the original resolved_at.
    row = asyncio.run(_step(lambda r: fb_service.set_reply(r, "Rettet i produksjon.", now=t_reply)))
    assert row.resolved_at is not None and as_utc(row.resolved_at) == t_done
    assert row.changed_at is not None and as_utc(row.changed_at) == t_reply

    # Marking done a second time preserves the original resolved_at.
    row = asyncio.run(
        _step(lambda r: fb_service.set_status(r, FeedbackStatus.DONE, now=t_dup_done))
    )
    assert row.resolved_at is not None and as_utc(row.resolved_at) == t_done

    # Reopening (or declining) clears resolved_at; closing again logs the new timestamp.
    row = asyncio.run(
        _step(lambda r: fb_service.set_status(r, FeedbackStatus.PLANNED, now=t_reopen))
    )
    assert row.resolved_at is None

    row = asyncio.run(
        _step(lambda r: fb_service.set_status(r, FeedbackStatus.DONE, now=t_done_again))
    )
    assert row.resolved_at is not None and as_utc(row.resolved_at) == t_done_again
    assert client.get(f"{URL}/{reference}").json()["resolved_at"] == "2026-12-12T18:00:00Z"


def test_reply_emails_contact_address_without_echoing_submission_text(
    client: TestClient,
    operator: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mailer = RecordingMailer()
    monkeypatch.setattr(triage, "_build_mailer", lambda: mailer)
    secret_submission = "Hemmelig tekst med orgnr 910000004 og konto 3100."
    reference = _send(
        client,
        text=secret_submission,
        page="/mva-justeringer/",
        contact_email="sender@example.no",
    ).json()["reference"]

    assert operator("reply", "1", "--status", "done", "Fikset og lagt ut i dag.") == 0
    out = capsys.readouterr().out
    assert "e-mail handed to RecordingMailer" in out
    assert "sender@example.no" not in out

    # Saved reply and status in DB.
    item = client.get(f"{URL}/{reference}").json()
    assert item["reply"] == "Fikset og lagt ut i dag."
    assert item["status"] == "done"

    # E-mail went to contact_email with operator's reply, Reply-To kontakt@myntos.no,
    # inline brand logo, and NEVER the sender's raw submission text.
    sent = mailer.only
    assert sent.to == "sender@example.no"
    assert sent.from_address == "kontakt@myntos.no"
    assert sent.reply_to == "kontakt@myntos.no"
    assert "Takk for tilbakemeldingen din" in sent.subject
    assert "#1" in sent.subject
    assert "Fikset og lagt ut i dag." in sent.text
    assert sent.html is not None and "Fikset og lagt ut i dag." in sent.html
    assert "https://no.trustpilot.com/review/myntos.no" in sent.text
    assert 'href="https://no.trustpilot.com/review/myntos.no"' in sent.html
    assert len(sent.images) == 1
    assert "910000004" not in sent.text
    assert "Hemmelig" not in sent.text
    assert "910000004" not in sent.html
    assert "Hemmelig" not in sent.html


def test_feedback_reply_trustpilot_link_follows_brand_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Custom brands omit Myntos's Trustpilot link unless they set their own."""
    from myntos import ext
    from myntos.domain.feedback.mail import feedback_reply
    from myntos.domain.feedback.models import FeedbackKind

    default_mail = feedback_reply(
        to="kari@example.no",
        number=7,
        kind=FeedbackKind.IMPROVEMENT,
        reply="Takk for forslaget!",
    )
    assert "https://no.trustpilot.com/review/myntos.no" in default_mail.text
    assert default_mail.html is not None
    assert 'href="https://no.trustpilot.com/review/myntos.no"' in default_mail.html

    no_review_brand = ext.BrandConfig(name="Nordbok", contact_email="kontakt@nordbok.no")
    monkeypatch.setattr(ext, "brand", lambda: no_review_brand)
    quiet_mail = feedback_reply(
        to="kari@example.no",
        number=8,
        kind=FeedbackKind.BUG,
        reply="Rettet i dag.",
    )
    assert "Trustpilot" not in quiet_mail.text
    assert quiet_mail.html is not None and "Trustpilot" not in quiet_mail.html
    assert "\n\n\n" not in quiet_mail.text

    custom_review_brand = ext.BrandConfig(
        name="Nordbok",
        contact_email="kontakt@nordbok.no",
        trustpilot_url="https://no.trustpilot.com/review/nordbok.no",
    )
    monkeypatch.setattr(ext, "brand", lambda: custom_review_brand)
    custom_mail = feedback_reply(
        to="kari@example.no",
        number=9,
        kind=FeedbackKind.REQUEST,
        reply="Lagt til!",
    )
    assert "https://no.trustpilot.com/review/nordbok.no" in custom_mail.text
    assert "Nordbok på Trustpilot" in custom_mail.text
    assert custom_mail.html is not None
    assert 'href="https://no.trustpilot.com/review/nordbok.no"' in custom_mail.html
    assert "myntos.no" not in custom_mail.text
    assert "myntos.no" not in custom_mail.html


def test_reply_skips_email_when_no_mail_flag_or_anonymous_or_mail_failure_keeps_reply(
    client: TestClient,
    operator: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mailer = RecordingMailer()
    monkeypatch.setattr(triage, "_build_mailer", lambda: mailer)

    # 1. Anonymous item -> no mail sent.
    anon_ref = _send(client).json()["reference"]
    assert operator("reply", "1", "Svar uten e-post.") == 0
    assert mailer.sent == []
    assert client.get(f"{URL}/{anon_ref}").json()["reply"] == "Svar uten e-post."

    # 2. Item with contact_email + --no-mail -> no mail sent.
    email_ref = _send(client, contact_email="kari@example.no").json()["reference"]
    assert operator("reply", "2", "--no-mail", "Kun lagret.") == 0
    assert mailer.sent == []
    assert client.get(f"{URL}/{email_ref}").json()["reply"] == "Kun lagret."

    # 3. Relay failure -> reply still committed, warning printed.
    class _FailingMailer:
        configured = True

        async def send(self, mail: Mail) -> Delivery:
            del mail
            return Delivery(sent=False, error="HTTP 502")

    monkeypatch.setattr(triage, "_build_mailer", _FailingMailer)
    capsys.readouterr()
    assert operator("reply", "2", "Nytt svar med feilet post.") == 0
    out = capsys.readouterr().out
    assert "WARNING: e-mail not sent: HTTP 502" in out
    assert client.get(f"{URL}/{email_ref}").json()["reply"] == "Nytt svar med feilet post."


def test_there_is_no_public_feedback_list(client: TestClient) -> None:
    """Nothing submitted by strangers is listed publicly; only /drift/ shows all feedback."""
    _send(client, text="Kari Nordmann i Fjell AS kan ikke sende faktura 1042 til kunden.")

    listed = client.get(URL)
    assert listed.status_code == 405
    assert "Kari" not in listed.text


def test_the_operator_can_delete_spam(client: TestClient, operator: Any) -> None:
    reference = _send(client).json()["reference"]

    assert operator("delete", "1") == 0

    assert client.get(f"{URL}/{reference}").status_code == 404


def test_an_unknown_number_is_an_error_not_a_crash(client: TestClient, operator: Any) -> None:
    assert operator("show", "99") == 1


def test_closed_items_are_deleted_after_the_retention_and_open_ones_are_kept(
    client: TestClient, database_url: str, operator: Any
) -> None:
    done = _send(client).json()["reference"]
    still_open = _send(client).json()["reference"]
    assert operator("status", "1", "done") == 0
    long_ago = utc_now() - timedelta(days=400)
    with _sync(database_url).begin() as db:
        db.execute(
            sa.text("update feedback set changed_at = :at, created_at = :at"), {"at": long_ago}
        )

    assert operator("purge") == 0

    assert client.get(f"{URL}/{done}").status_code == 404
    assert client.get(f"{URL}/{still_open}").status_code == 200


# --- Telling the operator, without the text ---------------------------------------------


def test_the_operator_is_told_once_per_quiet_hour_and_never_shown_the_text(
    client: TestClient, settings_env: pytest.MonkeyPatch, outbox: RecordingMailer
) -> None:
    settings_env.setenv("FEEDBACK_NOTIFY_TO", "tilbakemelding@myntos.no")
    get_settings.cache_clear()

    _send(client, contact_email="hemmeligsender@example.no")
    _send(client, kind="request", text="Et ønske til, rett etter det første.")

    notice = outbox.only
    assert notice.to == "tilbakemelding@myntos.no"
    assert "nummer 1" in notice.text
    assert "Lagre" not in notice.text
    assert "Lagre" not in notice.subject
    assert "hemmeligsender@example.no" not in notice.text
    assert "hemmeligsender@example.no" not in notice.subject


def test_nobody_is_told_when_nobody_is_configured(
    client: TestClient, outbox: RecordingMailer
) -> None:
    _send(client)

    assert outbox.sent == []


# --- Not in the access log --------------------------------------------------------------


def _access_record(path: str) -> logging.LogRecord:
    # The shape uvicorn logs: client address, method, path, HTTP version, status.
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("203.0.113.7:0", "POST", path, "1.1", 201),
        None,
    )


def test_the_feedback_routes_leave_no_line_in_the_access_log(client: TestClient) -> None:
    """``create_app`` has run (the client fixture), so the filter is on uvicorn's logger."""
    access = logging.getLogger("uvicorn.access")
    keep_out_of_the_access_log()

    assert not access.filter(_access_record(URL))
    assert not access.filter(_access_record(f"{URL}/AAAAAAAAAAAAAAAAAAAA"))
    assert not access.filter(_access_record(f"{URL}/AAAAAAAAAAAAAAAAAAAA/skjermbilde"))
    assert access.filter(_access_record("/api/v1/health"))
    # Installed once, however many apps are made.
    assert sum(type(f).__name__ == "_NotTheFeedbackRoutes" for f in access.filters) == 1


# --- Optional screenshot attachment -----------------------------------------------------


def _jpeg_with_exif() -> bytes:
    from io import BytesIO

    from PIL import Image

    img = Image.new("RGB", (80, 60), color=(24, 110, 190))
    exif = img.getexif()
    exif[0x010F] = "SecretCameraMake"
    exif[0x013B] = "SecretSenderName"
    buf = BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    raw = buf.getvalue()
    assert b"SecretCameraMake" in raw
    return raw


def _small_png() -> bytes:
    from io import BytesIO

    from PIL import Image

    img = Image.new("RGBA", (32, 24), color=(15, 92, 74, 200))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_screenshot_upload_strips_exif_and_serves_with_hardened_headers(
    client: TestClient,
) -> None:
    from io import BytesIO

    from PIL import Image

    reference = _send(client).json()["reference"]
    assert client.get(f"{URL}/{reference}").json()["has_screenshot"] is False
    assert client.get(f"{URL}/{reference}/skjermbilde").status_code == 404

    uploaded = write(
        client,
        "PUT",
        f"{URL}/{reference}/skjermbilde",
        files={"file": ("feil.jpg", _jpeg_with_exif(), "image/jpeg")},
    )
    assert uploaded.status_code == 200, uploaded.text
    item = uploaded.json()
    assert item["has_screenshot"] is True
    assert item["screenshot_content_type"] in {"image/png", "image/jpeg"}
    assert item["screenshot_byte_size"] > 0

    fetched = client.get(f"{URL}/{reference}/skjermbilde")
    assert fetched.status_code == 200
    assert fetched.headers["x-content-type-options"] == "nosniff"
    assert fetched.headers["cache-control"] == "no-store"
    assert b"SecretCameraMake" not in fetched.content
    assert b"SecretSenderName" not in fetched.content
    with Image.open(BytesIO(fetched.content)) as cleaned:
        assert cleaned.size == (80, 60)
        assert not cleaned.getexif()


def test_screenshot_rejects_non_image_empty_and_non_new_items(
    client: TestClient, operator: Any
) -> None:
    reference = _send(client).json()["reference"]

    bad_type = write(
        client,
        "PUT",
        f"{URL}/{reference}/skjermbilde",
        files={"file": ("not-an-image.txt", b"hello world", "text/plain")},
    )
    assert bad_type.status_code == 422
    assert bad_type.json()["code"] == "invalid_feedback"

    empty = write(
        client,
        "PUT",
        f"{URL}/{reference}/skjermbilde",
        files={"file": ("empty.png", b"", "image/png")},
    )
    assert empty.status_code == 422
    assert empty.json()["code"] == "invalid_feedback"

    # Once the operator has read the item, uploading a screenshot is refused.
    assert operator("status", "1", "read") == 0
    too_late = write(
        client,
        "PUT",
        f"{URL}/{reference}/skjermbilde",
        files={"file": ("late.png", _small_png(), "image/png")},
    )
    assert too_late.status_code == 422
    assert too_late.json()["code"] == "invalid_feedback"


def test_withdrawing_feedback_deletes_attached_screenshot_object(
    client: TestClient, database_url: str
) -> None:
    import asyncio

    from myntos.api.deps import get_document_storage
    from myntos.storage.base import ObjectNotFoundError

    reference = _send(client).json()["reference"]
    uploaded = write(
        client,
        "PUT",
        f"{URL}/{reference}/skjermbilde",
        files={"file": ("skjermbilde.png", _small_png(), "image/png")},
    )
    assert uploaded.status_code == 200, uploaded.text

    with _sync(database_url).connect() as db:
        key = db.execute(sa.text("select screenshot_storage_key from feedback")).scalar_one()
    assert isinstance(key, str) and key

    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    assert asyncio.run(storage.load(key))

    withdrawn = write(client, "DELETE", f"{URL}/{reference}")
    assert withdrawn.status_code == 204
    with pytest.raises(ObjectNotFoundError):
        asyncio.run(storage.load(key))


def test_purge_closed_deletes_attached_screenshot_objects(
    client: TestClient, database_url: str, operator: Any
) -> None:
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from myntos.api.deps import get_document_storage
    from myntos.domain.feedback import service as fb_service
    from myntos.storage.base import ObjectNotFoundError

    reference = _send(client).json()["reference"]
    uploaded = write(
        client,
        "PUT",
        f"{URL}/{reference}/skjermbilde",
        files={"file": ("old.png", _small_png(), "image/png")},
    )
    assert uploaded.status_code == 200, uploaded.text
    assert operator("status", "1", "done") == 0

    long_ago = utc_now() - timedelta(days=400)
    with _sync(database_url).begin() as db:
        key = db.execute(sa.text("select screenshot_storage_key from feedback")).scalar_one()
        db.execute(
            sa.text("update feedback set changed_at = :at, created_at = :at"), {"at": long_ago}
        )
    assert isinstance(key, str) and key

    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async def _run_purge() -> int:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                removed = await fb_service.purge_closed(db, retention_days=365, storage=storage)
                await db.commit()
                return removed
        finally:
            await engine.dispose()

    assert asyncio.run(_run_purge()) == 1
    assert client.get(f"{URL}/{reference}").status_code == 404
    with pytest.raises(ObjectNotFoundError):
        asyncio.run(storage.load(key))
