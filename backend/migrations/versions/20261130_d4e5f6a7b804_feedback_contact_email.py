"""Add optional ``feedback.contact_email`` and drop unused public ``feedback.summary``.

Feedback remains anonymous by default: the table still has no ``user_id``,
``company_id``, IP address, user agent or foreign key, and the public route
never reads sessions or tokens. When a sender chooses to type an e-mail
address so the operator can reply directly, it is stored in ``contact_email``
(RFC 5321 maximum length 254), read only by the operator on ``/drift/`` (and
in ``triage``), never mailed in the Cloudflare ping, and deleted with the row
on withdrawal or retention purge.

The public feedback list (``GET /api/v1/tilbakemeldinger``) was removed by
owner decision so nothing submitted by strangers is ever shown publicly;
feedback is read only on ``/drift/`` and via each sender's own secret
reference. The ``summary`` column that backed public listing is dropped.

**What it infers:** nothing. Pre-existing rows keep ``contact_email`` as
``NULL`` and drop any legacy ``summary`` value.

**What it refuses to guess:** sender identity for pre-existing feedback rows.
Nothing in Myntos links an existing feedback row to an account or session, by
design (docs/feedback.md).

Revision ID: d4e5f6a7b804
Revises: c3d4e5f6a703
Create Date: 2026-11-30 22:35:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4e5f6a7b804"
down_revision: str | None = "c3d4e5f6a703"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("feedback") as batch:
        batch.add_column(sa.Column("contact_email", sa.String(length=254), nullable=True))
        batch.drop_column("summary")


def downgrade() -> None:
    with op.batch_alter_table("feedback") as batch:
        batch.add_column(sa.Column("summary", sa.String(length=300), nullable=True))
        batch.drop_column("contact_email")
