"""ORM model for a company's revocable iCal (.ics) deadline subscription feed.

One optional row per company holding only the SHA-256 hash of a 256-bit opaque
token. Calendar applications (Apple Calendar, Google Calendar, Outlook) cannot
send session cookies or bearer headers when polling a subscribed ``.ics`` feed,
so the URL carries the secret token directly; storing only its hash ensures a
database leak reveals no live subscription links, and rotating or deleting the
row immediately invalidates every copy of the old URL.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from myntos.db.base import Base
from myntos.domain.identity.models import TOKEN_HASH_LENGTH


class CompanyCalendarFeed(Base):
    """Per-company revocable iCal feed credential (SHA-256 hash only)."""

    __tablename__ = "company_calendar_feed"
    __table_args__ = (
        UniqueConstraint("company_id", name="uq_company_calendar_feed_company_id"),
        UniqueConstraint("token_hash", name="uq_company_calendar_feed_token_hash"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(TOKEN_HASH_LENGTH))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
