"""Invoice order and project references: keep PO, quote, and project apart.

On ``party`` (customers' invoicing settings):

1. ``default_order_reference`` (``String(128)``, nullable): the customer's
   standing purchase order number (EN 16931 BT-13), copied onto new invoice
   drafts that carry no order reference of their own.

On ``sales_document``, so that ``order_reference`` means the buyer's PO only:

2. ``sales_order_reference`` (``String(128)``, nullable): our own quote or
   order number (BT-14, ``SalesOrderID``).
3. ``project_reference`` (``String(128)``, nullable): the project the invoice
   is for (BT-11, ``ProjectReference``).

**What it infers:** every existing party starts with no default PO number, and
a *draft* invoice whose quote records ``quote.converted_invoice_id`` pointing
to that draft and whose ``order_reference`` equals that quote's number moves
the quote number into ``sales_order_reference``.

**What it refuses to guess:** issued invoices keep their ``order_reference``
untouched because their EHF is frozen, and a project code on a draft has no
recorded foreign-key link so it stays in ``order_reference`` for the user to
adjust.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a5c6d7e8f915"
down_revision: str | Sequence[str] | None = "z4b5c6d7e814"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {col["name"] for col in sa.inspect(bind).get_columns(table_name)}


def upgrade() -> None:
    party_cols = _existing_columns("party")
    if "default_order_reference" not in party_cols:
        op.add_column(
            "party", sa.Column("default_order_reference", sa.String(length=128), nullable=True)
        )

    sales_doc_cols = _existing_columns("sales_document")
    if "sales_order_reference" not in sales_doc_cols:
        op.add_column(
            "sales_document",
            sa.Column("sales_order_reference", sa.String(length=128), nullable=True),
        )
    if "project_reference" not in sales_doc_cols:
        op.add_column(
            "sales_document",
            sa.Column("project_reference", sa.String(length=128), nullable=True),
        )

    op.execute(
        sa.text(
            "UPDATE sales_document "
            "SET sales_order_reference = order_reference, order_reference = NULL "
            "WHERE status = 'utkast' AND order_reference IS NOT NULL "
            "AND sales_order_reference IS NULL AND EXISTS ("
            "  SELECT 1 FROM quote "
            "  WHERE quote.converted_invoice_id = sales_document.id "
            "  AND quote.quote_number = sales_document.order_reference"
            ")"
        )
    )


def downgrade() -> None:
    # The reverse of the move above, so a draft does not lose its quote number.
    op.execute(
        sa.text(
            "UPDATE sales_document SET order_reference = sales_order_reference "
            "WHERE status = 'utkast' AND order_reference IS NULL "
            "AND sales_order_reference IS NOT NULL"
        )
    )
    with op.batch_alter_table("sales_document") as batch:
        batch.drop_column("project_reference")
        batch.drop_column("sales_order_reference")
    with op.batch_alter_table("party") as batch:
        batch.drop_column("default_order_reference")
