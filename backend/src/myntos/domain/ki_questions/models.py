"""Database table for anonymous, PII-redacted AI questions (``ki_question_log``).

Like :mod:`myntos.domain.server_errors.models` and :mod:`myntos.domain.feedback.models`,
what this table deliberately leaves out is the design:

- no ``company_id``, no ``user_id``, no ``thread_id``, no IP address, no user
  agent, and no foreign keys at all;
- every question is passed through :mod:`myntos.domain.ki_questions.redact`
  before storage (replacing the company's own name, user's own name, known
  counterparty names, emails, orgnrs, national IDs, bank accounts/IBANs, phone
  numbers, external URLs, and monetary amounts with placeholders) and capped at
  :data:`MAX_QUESTION_CHARS`;
- ``route_href`` holds only a normalized static Myntos path (never an ID or
  secret query parameter).

Rows are read exclusively by the deployment operator on ``/drift/`` behind the
operator key and are purged automatically after 30 days by the daily lifespan
task in ``myntos.main``.
"""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base

MAX_QUESTION_CHARS = 500
SURFACE_LENGTH = 32
OUTCOME_LENGTH = 32
ROUTE_HREF_LENGTH = 120
LEVEL_LENGTH = 16
LANGUAGE_LENGTH = 8


class KiQuestionSurface(enum.StrEnum):
    """Which AI input surface in Myntos received the question."""

    FRONTPAGE = "frontpage"
    CHAT = "chat"
    HELP = "help"
    TIMELISTER = "timelister"
    ANSATT = "ansatt"
    FAKTURA = "faktura"
    BILAG = "bilag"


class KiQuestionLog(Base):
    """One anonymized, PII-redacted question or prompt asked to a Myntos AI."""

    __tablename__ = "ki_question_log"
    __table_args__ = (
        Index("ix_ki_question_log_created_at", "created_at"),
        Index("ix_ki_question_log_surface_created_at", "surface", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    surface: Mapped[str] = mapped_column(String(SURFACE_LENGTH))
    question: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(String(OUTCOME_LENGTH))
    route_href: Mapped[str | None] = mapped_column(String(ROUTE_HREF_LENGTH))
    ki_level: Mapped[str | None] = mapped_column(String(LEVEL_LENGTH))
    ki_used: Mapped[bool] = mapped_column(Boolean, default=True)
    language: Mapped[str] = mapped_column(String(LANGUAGE_LENGTH), default="nb")
    redacted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
