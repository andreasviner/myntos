"""SQLAlchemy models for OAuth 2.1 + PKCE and developer sandbox companies.

- :class:`OAuthClient`: public OAuth 2.1 client registered by a developer
  (e.g. Claude Desktop, Cursor, custom MCP client) with exact allowed redirect URIs.
- :class:`OAuthAuthCode`: short-lived single-use authorization code bound to
  ``(client_id, user_id, company_id, redirect_uri, scopes, code_challenge)``
  requiring PKCE S256.
- :class:`SandboxCompany`: marks an isolated synthetic demo company created for
  API/OAuth/MCP testing so it can be reset or deleted cleanly without ever
  touching real bookkeeping companies.

All constraint and index names obey PostgreSQL's 63-byte limit with unprefixed
``CheckConstraint`` names (``db/base.py`` prepends ``ck_<table>_`` automatically).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base


class OAuthClient(Base):
    """Registered OAuth 2.1 public client (PKCE-only, no client secret)."""

    __tablename__ = "oauth_client"
    __table_args__ = (
        UniqueConstraint("client_id", name="uq_oauth_client_client_id"),
        Index("ix_oauth_client_creator", "created_by_user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # JSON array of exact allowed redirect URIs (https:// or loopback http://localhost).
    redirect_uris_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_oauth_client_creator"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OAuthAuthCode(Base):
    """Single-use OAuth 2.1 authorization code requiring PKCE S256."""

    __tablename__ = "oauth_auth_code"
    __table_args__ = (
        UniqueConstraint("code_hash", name="uq_oauth_auth_code_hash"),
        CheckConstraint("code_challenge_method = 'S256'", name="pkce_s256"),
        CheckConstraint("expires_at > created_at", name="exp_after_crt"),
        Index("ix_oauth_code_client_exp", "client_id", "expires_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE", name="fk_oauth_code_user"),
        nullable=False,
    )
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_oauth_code_company"),
        nullable=False,
    )
    redirect_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    # Space-separated scopes (e.g. "read", "read write", "read approval:write").
    scopes: Mapped[str] = mapped_column(String(255), nullable=False)
    code_challenge: Mapped[str] = mapped_column(String(128), nullable=False)
    code_challenge_method: Mapped[str] = mapped_column(String(16), nullable=False, default="S256")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class SandboxCompany(Base):
    """Marker table for isolated synthetic developer sandbox companies."""

    __tablename__ = "sandbox_company"
    __table_args__ = (
        UniqueConstraint("company_id", name="uq_sandbox_company_id"),
        Index("ix_sandbox_creator", "created_by_user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_sandbox_company"),
        nullable=False,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_sandbox_creator"),
        nullable=True,
    )
    template: Mapped[str] = mapped_column(String(32), nullable=False, default="as_demo")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    last_reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
