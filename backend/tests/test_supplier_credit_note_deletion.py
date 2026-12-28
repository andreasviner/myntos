"""Books with an offset supplier credit note can still be deleted or reset.

The offset points at the credit note, the invoice, and the voucher with
RESTRICT, so it has to go first.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.auth.oauth_mcp.sandbox import _clear_sandbox_transactional_data
from myntos.domain.leverandor.models import SupplierCreditNoteApplication, SupplierInvoice
from tests.conftest import write
from tests.test_company_closure import KEPT_UNTIL, close, purge
from tests.test_supplier_credit_note_offset import (
    _create_supplier,
    _create_supplier_doc,
    _setup_company,
)

NAME = "Avregning Drift AS"


def _offset_books(client: TestClient) -> int:
    company_id: int = _setup_company(client, name=NAME)["id"]
    supplier = _create_supplier(client, company_id)
    invoice, credit_note = (
        _create_supplier_doc(
            client,
            company_id,
            supplier["id"],
            invoice_number=number,
            gross_amount="1250.00",
            is_credit_note=number == "K-1",
        )
        for number in ("F-1", "K-1")
    )
    offset = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer/{credit_note['id']}/avregn",
        json={"supplier_invoice_id": invoice["id"]},
    )
    assert offset.status_code == 201, offset.text
    return company_id


def test_the_purge_deletes_books_with_an_offset_credit_note(
    client: TestClient, database_url: str, tmp_path: Path
) -> None:
    company_id = _offset_books(client)
    assert close(client, company_id, name=NAME).status_code == 200

    day_after = KEPT_UNTIL + timedelta(days=1)
    assert purge(database_url, tmp_path / "bilag", day_after) == [company_id]


def test_a_sandbox_with_an_offset_credit_note_can_be_reset(
    client: TestClient, database_url: str
) -> None:
    company_id = _offset_books(client)

    async def reset() -> list[int | None]:
        engine = create_async_engine(database_url)

        @sa.event.listens_for(engine.sync_engine, "connect")
        def _foreign_keys(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        try:
            async with async_sessionmaker(engine)() as db:
                await _clear_sandbox_transactional_data(db, company_id)
                await db.commit()
                return [
                    await db.scalar(sa.select(sa.func.count()).select_from(table))
                    for table in (SupplierCreditNoteApplication, SupplierInvoice)
                ]
        finally:
            await engine.dispose()

    assert asyncio.run(reset()) == [0, 0]
