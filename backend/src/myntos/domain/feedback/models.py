"""The one table feedback is kept in, and what it deliberately leaves out.

Anybody may send Myntos a bug report, an improvement or a wish, signed in or
not, from the page, the in-page feedback window or through the API, and nothing
about who sent it is collected automatically. That is a property of the table,
not of the code that writes to it: there is no ``user_id``, no ``company_id``,
no IP address and no user agent, so no future query, export or careless join
can recover what was never stored. A sender who is signed in sends their
session cookie with the request like any other, and the route never reads it
(``myntos.api.v1.feedback``). If the sender *chooses* to enter an optional
``contact_email`` so the operator can reply directly, only that typed string is
stored, never read from an account, never mailed through Cloudflare in the
operator ping, and never published.

What the sender gets instead of an identity is a **reference**: 120 random
bits, shown once, that lets whoever holds it read the answer and withdraw what
they wrote. It is stored as a SHA-256 digest like every other credential in
Myntos, because it is one: it deletes a row. The owner refers to items by
``id``, which is never a way in.

Feedback is **never** shown publicly: only the operator reads it on ``/drift/``
(and through ``triage`` on the machine), and only the holder of the secret
reference can read their own item back.
"""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import DateTime, Enum, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base

# SHA-256, hex.
REFERENCE_HASH_LENGTH = 64

# Long enough for a page address with its query string, short enough that the
# field cannot carry a second message.
PAGE_LENGTH = 300

# The name an agent gives itself («Claude», «mitt-skript»), as for a key's
# last_used_client. A label, not an identity: it is whatever the sender typed.
AGENT_NAME_LENGTH = 80

# RFC 5321 maximum email address length. Optional and voluntarily typed by the
# sender when they want a direct reply; never populated from a session or account.
CONTACT_EMAIL_LENGTH = 254


class FeedbackKind(enum.StrEnum):
    """What the sender thinks it is. Bokmål on the page: «Feil», «Forbedring», «Ønske»."""

    BUG = "bug"
    IMPROVEMENT = "improvement"
    REQUEST = "request"


class FeedbackSource(enum.StrEnum):
    """Who the sender says they are. Taken on trust, and never more than a hint.

    Kept because the two read differently: an agent reports the route that
    refused it and the field it could not fill, a person reports the button
    they could not find. Nothing is decided on it, so a sender who lies about
    it gains nothing.
    """

    PERSON = "person"
    AGENT = "agent"


class FeedbackStatus(enum.StrEnum):
    """Where an item has got to, as the operator sets it.

    ``new`` is the only state the application sets itself, and the only one
    the cap on unread items counts (``feedback_max_unread``).
    """

    NEW = "new"
    READ = "read"
    PLANNED = "planned"
    DONE = "done"
    DECLINED = "declined"


# The states an item ends in. Items in them are deleted after
# ``feedback_retention_days``; an item still being worked on is kept.
CLOSED_STATUSES = frozenset({FeedbackStatus.DONE, FeedbackStatus.DECLINED})


def _enum(kind: type[enum.StrEnum], name: str) -> Enum:
    # VARCHAR, not a native enum, as in identity.models: these lists are
    # expected to grow, and a native enum would make each addition an ALTER TYPE.
    return Enum(
        kind,
        name=name,
        native_enum=False,
        length=16,
        values_callable=lambda e: [member.value for member in e],
    )


class Feedback(Base):
    """One bug report, improvement or wish. See the module docstring for what is not here."""

    __tablename__ = "feedback"
    __table_args__ = (
        UniqueConstraint("reference_hash", name="uq_feedback_reference_hash"),
        # The cap's query: how many arrived in the last hour.
        Index("ix_feedback_created_at", "created_at"),
        # The cap on unread items, the operator's list, and the purge.
        Index("ix_feedback_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    reference_hash: Mapped[str] = mapped_column(String(REFERENCE_HASH_LENGTH))
    kind: Mapped[FeedbackKind] = mapped_column(_enum(FeedbackKind, "feedback_kind"))
    source: Mapped[FeedbackSource] = mapped_column(_enum(FeedbackSource, "feedback_source"))
    agent_name: Mapped[str | None] = mapped_column(String(AGENT_NAME_LENGTH))
    text: Mapped[str] = mapped_column(Text)
    # Where the sender was, if they said: a path on the site («/faktura/») or
    # a route («POST /api/v1/…»). Saves a round of «which page?».
    page: Mapped[str | None] = mapped_column(String(PAGE_LENGTH))
    # Optional e-mail address typed voluntarily by the sender so the operator
    # can reply directly. Never populated from a session, never sent through
    # Cloudflare notification mail, and never exposed on the public list.
    contact_email: Mapped[str | None] = mapped_column(String(CONTACT_EMAIL_LENGTH))
    status: Mapped[FeedbackStatus] = mapped_column(
        _enum(FeedbackStatus, "feedback_status"), default=FeedbackStatus.NEW
    )
    # The operator's answer, read only by whoever holds the reference (and the
    # operator on /drift/). Feedback is never shown publicly.
    reply: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # When the status or reply last changed: what the sender polling their
    # reference is waiting for, and where the retention period starts.
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the item was marked ``done`` (solved): preserved across later replies
    # or duplicate ``done`` saves, and cleared if reopened or declined, so
    # resolution times (such as average bug fix time) stay accurate.
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Optional EXIF-stripped screenshot stored encrypted in the EEA document
    # store (opaque key, never a user filename or identity). Deleted together
    # with the row on withdrawal, triage delete, or closing retention purge.
    screenshot_storage_key: Mapped[str | None] = mapped_column(String(255))
    screenshot_content_type: Mapped[str | None] = mapped_column(String(64))
    screenshot_byte_size: Mapped[int | None] = mapped_column(Integer)
