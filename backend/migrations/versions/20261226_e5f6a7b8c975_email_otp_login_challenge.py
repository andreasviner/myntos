"""Add nullable ``email_code_hash`` column on ``totp_login_challenge``.

Supports default email-code two-factor authentication on normal email+password
logins for verified accounts that have not enrolled an authenticator app (TOTP),
while leaving Google, Microsoft, Apple, and Passkey sign-ins unaffected.

**What it infers:** nothing. Pre-existing ``totp_login_challenge`` rows receive
``email_code_hash = NULL`` because every earlier row was a TOTP authenticator
challenge.

**What it refuses to guess:**
- Any emailed code for pre-existing challenge rows.
- Downgrading deletes rows where ``email_code_hash IS NOT NULL`` before
  dropping the column rather than converting email-code challenges into TOTP
  challenges.

Revision ID: e5f6a7b8c975
Revises: d4e5f6a7b874
Create Date: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5f6a7b8c975"
down_revision: str | Sequence[str] | None = "d4e5f6a7b874"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "totp_login_challenge"


def upgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch_op:
        batch_op.add_column(sa.Column("email_code_hash", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM totp_login_challenge WHERE email_code_hash IS NOT NULL"))
    with op.batch_alter_table(_TABLE) as batch_op:
        batch_op.drop_column("email_code_hash")
