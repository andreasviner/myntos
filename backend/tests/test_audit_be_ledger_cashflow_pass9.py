"""Regression tests for be-ledger-cashflow pass 9 audit fixes.

Covers:
- Explicit UTC timezone normalization (``as_utc``) on ``removed_at`` in
  ``_removed_attachment_response`` (``POST .../dokument/{id}/fjern`` and
  ``GET .../cashflow`` ``removed_attachments``) and on ``uploaded_at`` in
  ``duplicate_match_response`` (``POST .../dokument/duplikatsjekk``), so naive
  UTC timestamps returned by SQLite or driver-stripped rows never lose their
  UTC offset in JSON responses.
- ``POST /companies/{company_id}/cashflow/{voucher_id}/dokument`` refusing
  unposted transaction rows with 404 ``voucher_not_found`` without uploading
  orphan blobs to storage (consistent with ``reverse_cash_flow`` and
  ``attach_mail_documents_to_voucher``).
"""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.deps import get_document_storage
from myntos.api.v1.cashflow.helpers import (
    _removed_attachment_response,
    duplicate_match_response,
)
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.domain.bilag.models import Attachment
from myntos.domain.bilag.service import DuplicateAttachmentMatch
from myntos.domain.ledger.chart import CASH_JOURNAL_ID
from myntos.domain.ledger.models import Account, Journal, Transaction, TransactionLine
from tests.conftest import register, write
from tests.test_cashflow_api import PDF_BYTES, THIS_YEAR

ORGNR = "910000004"


def _setup_company(client: TestClient, *, email: str) -> dict[str, Any]:
    session = register(client, email=email, full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Audit Pass9 AS",
            "organisation_form": "AS",
            "first_financial_year": THIS_YEAR,
            "vat_registered": True,
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _has_utc_offset(iso_value: str) -> bool:
    parsed = datetime.fromisoformat(iso_value)
    return parsed.tzinfo is not None and parsed.utcoffset() == UTC.utcoffset(parsed)


# --- 1. Explicit UTC timestamps on removed_attachments & duplicate matches ----------


def test_attachment_helpers_attach_utc_to_naive_timestamps() -> None:
    naive = datetime(THIS_YEAR, 4, 10, 12, 30, 0)
    att = Attachment(
        id=1,
        company_id=1,
        transaction_pk=1,
        filename="kvittering.pdf",
        content_type="application/pdf",
        byte_size=len(PDF_BYTES),
        sha256="a" * 64,
        storage_key="bilag/test-key",
        removed_at=naive,
        removed_reason="Feil fil",
    )
    removed_resp = _removed_attachment_response(att, "Kari Nordmann")
    assert removed_resp.removed_at.tzinfo == UTC
    assert _has_utc_offset(removed_resp.model_dump(mode="json")["removed_at"])

    match = DuplicateAttachmentMatch(
        sha256="a" * 64,
        attachment_id=1,
        filename="kvittering.pdf",
        uploaded_at=naive,
        voucher_id=1,
        voucher_no=f"{THIS_YEAR}-0001",
        financial_year=THIS_YEAR,
        occurred_on=date(THIS_YEAR, 4, 10),
        description="Test",
        journal_id=CASH_JOURNAL_ID,
    )
    dup_resp = duplicate_match_response(match)
    assert dup_resp.uploaded_at.tzinfo == UTC
    assert _has_utc_offset(dup_resp.model_dump(mode="json")["uploaded_at"])


def test_duplicate_check_and_removed_attachments_serialize_utc_offsets(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p9-utc-timestamps@example.no")["id"]
    entry = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "datakostnad",
            "occurred_on": f"{THIS_YEAR}-04-10",
            "gross_amount": "1250.00",
            "description": "Skyhost lisens",
        },
    )
    assert entry.status_code == 201, entry.text
    voucher_id = entry.json()["id"]

    uploaded = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{voucher_id}/dokument",
        files={"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    att_id = uploaded.json()["id"]
    digest = hashlib.sha256(PDF_BYTES).hexdigest()

    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dokument/duplikatsjekk",
        json={"sha256": [digest]},
    )
    assert dup.status_code == 200, dup.text
    matches = dup.json()["matches"]
    assert len(matches) == 1
    assert _has_utc_offset(matches[0]["uploaded_at"]), matches[0]["uploaded_at"]

    removed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dokument/{att_id}/fjern",
        json={"reason": "Feil vedlegg"},
    )
    assert removed.status_code == 200, removed.text
    assert _has_utc_offset(removed.json()["removed_at"]), removed.json()["removed_at"]

    listed = client.get(f"/api/v1/companies/{cid}/cashflow")
    assert listed.status_code == 200, listed.text
    rows = listed.json()
    assert len(rows) == 1
    assert len(rows[0]["removed_attachments"]) == 1
    listed_removed_at = rows[0]["removed_attachments"][0]["removed_at"]
    assert _has_utc_offset(listed_removed_at), listed_removed_at


# --- 2. Upload document refuses unposted voucher without orphan storage blobs -------


@pytest.mark.asyncio
async def test_upload_document_refuses_unposted_voucher_without_storing_blob(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p9-unposted-upload@example.no")["id"]
    # Post one valid entry so the company's KONTANT journal exists.
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "datakostnad",
            "occurred_on": f"{THIS_YEAR}-04-10",
            "gross_amount": "500.00",
            "description": "Bokført bilag",
        },
    )
    assert posted.status_code == 201, posted.text

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async with sessions() as db:
        journal = await db.scalar(
            select(Journal).where(Journal.company_id == cid, Journal.journal_id == CASH_JOURNAL_ID)
        )
        assert journal is not None
        bank = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "1920")
        )
        cost = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "6810")
        )
        assert bank is not None and cost is not None
        draft_tx = Transaction(
            journal_id=journal.id,
            transaction_id=f"{THIS_YEAR}-9999",
            financial_year=THIS_YEAR,
            period=4,
            transaction_date=date(THIS_YEAR, 4, 11),
            gl_posting_date=date(THIS_YEAR, 4, 11),
            description="Ubokført utkast",
            posted_at=None,
        )
        draft_tx.lines = [
            TransactionLine(
                record_id="1",
                account_id=cost.id,
                description="Kostnad",
                debit=Decimal("100.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account_id=bank.id,
                description="Bank",
                debit=Decimal("0.00"),
                credit=Decimal("100.00"),
            ),
        ]
        db.add(draft_tx)
        await db.commit()
        draft_id = draft_tx.id

    stored_before = len(getattr(storage, "_objects", {}))
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{draft_id}/dokument",
        files={"file": ("utkast.pdf", PDF_BYTES, "application/pdf")},
    )
    assert res.status_code == 404, res.text
    assert res.json()["code"] == "voucher_not_found"
    assert len(getattr(storage, "_objects", {})) == stored_before
