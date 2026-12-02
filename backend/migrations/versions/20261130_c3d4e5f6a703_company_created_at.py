"""Record when each set of books was created: ``company.created_at``.

Added so the operator's page (``/drift/``, ``GET /api/v1/drift/statistikk``)
can plot active and newly created companies over time without relying on
``company_membership``, whose rows are deleted when a user erases their account.

**What it infers:** for pre-existing companies, ``created_at`` is backfilled to
the earliest recorded company-scoped timestamp across:

- ``company_membership.created_at`` (written in the same flush as ``company`` by
  ``create_company`` since ``d1a7f2c6b483`` on 2026-09-03, recovering the exact
  creation timestamp for every company set up after that revision),
- ``company_bank_account.created_at``,
- ``company_inbox_address.created_at``,
- ``company_register_snapshot.fetched_at``,
- ``company.verified_at``, ``company.register_synced_at`` and
  ``company.closed_at``,
- ``sales_document.created_at``,
- ``gl_transaction.posted_at`` (via ``journal``), and
- ``bilag_attachment.uploaded_at``.

Only when a company row has none of those timestamps does the migration fall
back to ``organization.created_at`` (and current UTC time if even that is
absent).

**What it refuses to guess:** it never backdates a company to
``organization.created_at`` when a company-scoped timestamp exists, because an
account routinely sets up additional companies weeks or months after signup.
Pre-2026-09-03 companies with no earlier verification, posting, invoice or
register snapshot therefore keep the ``d1a7f2c6b483`` membership backfill time
rather than a fabricated earlier date.

Revision ID: c3d4e5f6a703
Revises: b2c3d4e5f602
Create Date: 2026-11-30 22:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "c3d4e5f6a703"
down_revision: str | None = "b2c3d4e5f602"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

company_table = sa.table(
    "company",
    sa.column("id", sa.Integer),
    sa.column("organization_id", sa.Integer),
    sa.column("verified_at", sa.DateTime(timezone=True)),
    sa.column("register_synced_at", sa.DateTime(timezone=True)),
    sa.column("closed_at", sa.DateTime(timezone=True)),
    sa.column("created_at", sa.DateTime(timezone=True)),
)
organization_table = sa.table(
    "organization",
    sa.column("id", sa.Integer),
    sa.column("created_at", sa.DateTime(timezone=True)),
)
company_membership_table = sa.table(
    "company_membership",
    sa.column("company_id", sa.Integer),
    sa.column("created_at", sa.DateTime(timezone=True)),
)
company_bank_account_table = sa.table(
    "company_bank_account",
    sa.column("company_id", sa.Integer),
    sa.column("created_at", sa.DateTime(timezone=True)),
)
company_inbox_address_table = sa.table(
    "company_inbox_address",
    sa.column("company_id", sa.Integer),
    sa.column("created_at", sa.DateTime(timezone=True)),
)
company_register_snapshot_table = sa.table(
    "company_register_snapshot",
    sa.column("company_id", sa.Integer),
    sa.column("fetched_at", sa.DateTime(timezone=True)),
)
sales_document_table = sa.table(
    "sales_document",
    sa.column("company_id", sa.Integer),
    sa.column("created_at", sa.DateTime(timezone=True)),
)
journal_table = sa.table(
    "journal",
    sa.column("id", sa.Integer),
    sa.column("company_id", sa.Integer),
)
gl_transaction_table = sa.table(
    "gl_transaction",
    sa.column("journal_id", sa.Integer),
    sa.column("posted_at", sa.DateTime(timezone=True)),
)
bilag_attachment_table = sa.table(
    "bilag_attachment",
    sa.column("company_id", sa.Integer),
    sa.column("uploaded_at", sa.DateTime(timezone=True)),
)


def _as_utc(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        parsed = value
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _earliest_by_company(
    bind: sa.Connection,
    query: sa.Select[tuple[int, datetime | None]],
    earliest: dict[int, datetime],
) -> None:
    for company_id, raw in bind.execute(query).all():
        ts = _as_utc(raw)
        if ts is None:
            continue
        current = earliest.get(company_id)
        if current is None or ts < current:
            earliest[company_id] = ts


def upgrade() -> None:
    op.add_column(
        "company",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )

    bind = op.get_bind()
    companies = bind.execute(
        sa.select(
            company_table.c.id,
            company_table.c.organization_id,
            company_table.c.verified_at,
            company_table.c.register_synced_at,
            company_table.c.closed_at,
        )
    ).all()

    if companies:
        earliest: dict[int, datetime] = {}
        for company_id, _org_id, verified_at, register_synced_at, closed_at in companies:
            for raw in (verified_at, register_synced_at, closed_at):
                ts = _as_utc(raw)
                if ts is not None and (company_id not in earliest or ts < earliest[company_id]):
                    earliest[company_id] = ts

        for table, column in (
            (company_membership_table, company_membership_table.c.created_at),
            (company_bank_account_table, company_bank_account_table.c.created_at),
            (company_inbox_address_table, company_inbox_address_table.c.created_at),
            (company_register_snapshot_table, company_register_snapshot_table.c.fetched_at),
            (sales_document_table, sales_document_table.c.created_at),
            (bilag_attachment_table, bilag_attachment_table.c.uploaded_at),
        ):
            _earliest_by_company(
                bind,
                sa.select(table.c.company_id, sa.func.min(column))
                .where(column.is_not(None))
                .group_by(table.c.company_id),
                earliest,
            )

        _earliest_by_company(
            bind,
            sa.select(journal_table.c.company_id, sa.func.min(gl_transaction_table.c.posted_at))
            .join(gl_transaction_table, gl_transaction_table.c.journal_id == journal_table.c.id)
            .where(gl_transaction_table.c.posted_at.is_not(None))
            .group_by(journal_table.c.company_id),
            earliest,
        )

        org_created: dict[int, datetime] = {}
        for org_id, raw in bind.execute(
            sa.select(organization_table.c.id, organization_table.c.created_at)
        ).all():
            ts = _as_utc(raw)
            if ts is not None:
                org_created[org_id] = ts

        fallback_now = datetime.now(UTC)
        for company_id, org_id, *_ in companies:
            inferred = earliest.get(company_id) or org_created.get(org_id) or fallback_now
            bind.execute(
                company_table.update()
                .where(company_table.c.id == company_id)
                .values(created_at=inferred)
            )

    with op.batch_alter_table("company") as batch:
        batch.alter_column(
            "created_at",
            existing_type=sa.DateTime(timezone=True),
            nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("company") as batch:
        batch.drop_column("created_at")
