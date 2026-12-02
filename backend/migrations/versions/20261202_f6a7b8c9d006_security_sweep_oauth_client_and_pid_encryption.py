"""Add ``agent_key.oauth_client_id`` and encrypt/clear government PID columns.

1. Links OAuth 2.1-minted ``AgentKey`` rows back to their ``oauth_client`` so
   revoking an OAuth client immediately revokes every access/refresh token
   chain it ever issued (SEC-17).
2. Replaces permanent plaintext national IDs (``fødselsnummer``) in
   ``user_government_identity.pid`` (which was written but never read) with
   ``NULL``, and adds Fernet-encrypted ``government_login_attempt.sealed_pid``
   while clearing any legacy plaintext ``government_login_attempt.pid`` values
   (SEC-23).

**What it infers:** nothing. Pre-existing OAuth-minted agent keys keep
``oauth_client_id = NULL`` because their issuing client was not previously
recorded.

**What it refuses to guess:** which pre-existing ``agent_key`` row belonged to
which ``oauth_client``, or plaintext recovery of cleared short-lived
``government_login_attempt.pid`` values (in-flight ID-porten logins simply
re-authenticate).

Revision ID: f6a7b8c9d006
Revises: e5f6a7b8c905
Create Date: 2026-12-02 00:05:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f6a7b8c9d006"
down_revision: str | None = "e5f6a7b8c905"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("agent_key") as batch:
        batch.add_column(sa.Column("oauth_client_id", sa.String(length=64), nullable=True))
        batch.create_foreign_key(
            "fk_agent_key_oauth_client_id_oauth_client",
            "oauth_client",
            ["oauth_client_id"],
            ["client_id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_agent_key_oauth_client_id", ["oauth_client_id"])

    with op.batch_alter_table("user_government_identity") as batch:
        batch.alter_column(
            "pid",
            existing_type=sa.String(length=11),
            nullable=True,
        )
    op.execute(sa.text("UPDATE user_government_identity SET pid = NULL"))

    with op.batch_alter_table("government_login_attempt") as batch:
        batch.add_column(sa.Column("sealed_pid", sa.LargeBinary(), nullable=True))
    op.execute(sa.text("UPDATE government_login_attempt SET pid = NULL"))


def downgrade() -> None:
    with op.batch_alter_table("government_login_attempt") as batch:
        batch.drop_column("sealed_pid")

    op.execute(sa.text("UPDATE user_government_identity SET pid = '' WHERE pid IS NULL"))
    with op.batch_alter_table("user_government_identity") as batch:
        batch.alter_column(
            "pid",
            existing_type=sa.String(length=11),
            nullable=False,
        )

    with op.batch_alter_table("agent_key") as batch:
        batch.drop_index("ix_agent_key_oauth_client_id")
        batch.drop_constraint("fk_agent_key_oauth_client_id_oauth_client", type_="foreignkey")
        batch.drop_column("oauth_client_id")
