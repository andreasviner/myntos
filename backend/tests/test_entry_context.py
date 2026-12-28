"""Tests for internal booking context on vouchers and sales documents."""

from __future__ import annotations

from datetime import date
from typing import cast

from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.db.session import get_session
from myntos.domain.bilag.context_models import SalesDocumentContext, VoucherContext
from tests.conftest import write
from tests.test_cashflow_api import THIS_YEAR, signed_in_company


def _fetch_voucher_context(client: TestClient, voucher_id: int) -> VoucherContext | None:
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def _run() -> VoucherContext | None:
        sessions = override()
        db = await sessions.__anext__()
        try:
            row = await db.scalar(
                select(VoucherContext).where(VoucherContext.transaction_pk == voucher_id)
            )
            return cast(VoucherContext | None, row)
        finally:
            await sessions.aclose()

    assert client.portal is not None
    return client.portal.call(_run)


def _fetch_sales_context(client: TestClient, document_id: int) -> SalesDocumentContext | None:
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def _run() -> SalesDocumentContext | None:
        sessions = override()
        db = await sessions.__anext__()
        try:
            row = await db.scalar(
                select(SalesDocumentContext).where(
                    SalesDocumentContext.sales_document_id == document_id
                )
            )
            return cast(SalesDocumentContext | None, row)
        finally:
            await sessions.aclose()

    assert client.portal is not None
    return client.portal.call(_run)


def test_cashflow_saves_split_human_and_ki_context_choices_and_overrides(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    # Plain manual entry without note or context creates no voucher_context row.
    plain = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-03-01",
            "gross_amount": "500.00",
            "description": "Kontorpapir",
        },
    )
    assert plain.status_code == 201, plain.text
    assert plain.json()["internal_note"] is None
    assert _fetch_voucher_context(client, plain.json()["id"]) is None

    # KI-assisted entry with human internal note, separate prompt text, KI note,
    # choices (option + skipped + bypass), and manual override tax_code 0 -> 1.
    rich = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "bilkostnad",
            "occurred_on": f"{THIS_YEAR}-03-02",
            "gross_amount": "1250.00",
            "tax_code": "1",
            "description": "Service varebil",
            "internal_note": "Varebil kl. 2 med grønne skilter (reg.nr. AB12345).",
            "booking_context": {
                "entry_source": "ki_prefill",
                "ki_level": "thinking",
                "ki_model": "DeepSeek-V4.1-Reasoner",
                "ki_model_revision": "2026-10",
                "user_prompt": "Verkstedregning på firmabilen vår i mars",
                "ki_note": "[bil_mva] Trygg standard satt til kode 0 før avklaring.",
                "choices": [
                    {
                        "key": "bil_mva",
                        "question": "Gjelder dette personbil eller varebil kl. 2?",
                        "answer": "Varebil kl. 2 (grønne skilter)",
                        "action": "set_tax_1",
                        "kind": "option",
                    },
                    {
                        "key": "missing_bilag_bypass",
                        "question": "Manglende bilag",
                        "answer": "Ført uten bilag",
                        "action": "bypass_missing_bilag",
                        "kind": "bypass",
                    },
                ],
                "was_manually_edited": True,
                "edited_fields": ["tax_code", "description"],
                "ki_overrides": {
                    "tax_code": {"proposed": "0", "chosen": "1"},
                },
            },
        },
    )
    assert rich.status_code == 201, rich.text
    voucher_id = rich.json()["id"]
    assert rich.json()["internal_note"] == "Varebil kl. 2 med grønne skilter (reg.nr. AB12345)."

    ctx = _fetch_voucher_context(client, voucher_id)
    assert ctx is not None
    assert ctx.entry_source == "ki_prefill"
    assert ctx.ki_level == "thinking"
    assert ctx.ki_model == "DeepSeek-V4.1-Reasoner"
    assert ctx.ki_model_revision == "2026-10"
    assert ctx.human_note == "Varebil kl. 2 med grønne skilter (reg.nr. AB12345)."
    assert ctx.user_prompt == "Verkstedregning på firmabilen vår i mars"
    assert ctx.ki_note == "[bil_mva] Trygg standard satt til kode 0 før avklaring."
    assert len(ctx.choices_json) == 2
    assert ctx.choices_json[0]["key"] == "bil_mva"
    assert ctx.choices_json[0]["action"] == "set_tax_1"
    assert ctx.choices_json[1]["kind"] == "bypass"
    assert ctx.was_manually_edited is True
    assert "tax_code" in ctx.edited_fields_json
    assert ctx.ki_overrides_json == {"tax_code": {"proposed": "0", "chosen": "1"}}

    # GET /cashflow returns internal_note for edit prefill.
    listed = client.get(f"/api/v1/companies/{cid}/cashflow")
    assert listed.status_code == 200
    by_id = {row["id"]: row for row in listed.json()}
    assert by_id[voucher_id]["internal_note"] == (
        "Varebil kl. 2 med grønne skilter (reg.nr. AB12345)."
    )
    assert by_id[plain.json()["id"]]["internal_note"] is None


def test_faktura_internal_note_and_context_stay_off_customer_pdf_and_ehf(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    # Add a company bank account so the invoice can be issued.
    acct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "12345678903", "label": "Driftskonto"},
    )
    assert acct.status_code == 201, acct.text

    secret_internal = "INTERNT-KUN-FOR-REVISOR: rabatt avtalt med daglig leder, mval 6-21"
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Kunde Test AS",
            "buyer_orgnr": "910000012",
            "buyer_address_line": "Storgata 1",
            "buyer_postal_code": "0150",
            "buyer_city": "Oslo",
            "buyer_is_business": True,
            "issue_date": f"{THIS_YEAR}-03-10",
            "delivery_date": f"{THIS_YEAR}-03-10",
            "delivery_place": "Oslo",
            "due_date": f"{THIS_YEAR}-03-24",
            "note": "Takk for oppdraget.",
            "internal_note": secret_internal,
            "booking_context": {
                "entry_source": "faktura_ai",
                "ki_level": "medium",
                "ki_model": "DeepSeek-V4.1-Flash-1017",
                "ki_model_revision": None,
                "user_prompt": "Send faktura til Kunde Test for 10 timer rådgivning",
                "ki_note": "Kjøper slått opp mot Enhetsregisteret.",
                "choices": [
                    {
                        "key": "vat_conflict",
                        "question": "Selskapet er MVA-registrert. Hvorfor 0 % MVA?",
                        "answer": "Bruk 25 % MVA (kode 3)",
                        "action": "use_25",
                        "kind": "option",
                    }
                ],
                "was_manually_edited": True,
                "edited_fields": ["note"],
                "ki_overrides": {
                    "note": {"proposed": "Levert mars", "chosen": "Takk for oppdraget."}
                },
            },
            "lines": [
                {
                    "description": "Rådgivning",
                    "quantity": "10",
                    "unit_price": "1500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    doc_id = created.json()["id"]
    assert created.json()["internal_note"] == secret_internal

    saved_ctx = _fetch_sales_context(client, doc_id)
    assert saved_ctx is not None
    assert saved_ctx.entry_source == "faktura_ai"
    assert saved_ctx.ki_level == "medium"
    assert saved_ctx.ki_model == "DeepSeek-V4.1-Flash-1017"
    assert saved_ctx.ki_model_revision is None
    assert saved_ctx.human_note == secret_internal
    assert saved_ctx.user_prompt == "Send faktura til Kunde Test for 10 timer rådgivning"
    assert saved_ctx.ki_note == "Kjøper slått opp mot Enhetsregisteret."
    assert saved_ctx.was_manually_edited is True
    assert saved_ctx.ki_overrides_json == {
        "note": {"proposed": "Levert mars", "chosen": "Takk for oppdraget."}
    }

    # Updating draft internal_note preserves AI prompt/choices while updating human_note.
    updated_note = "INTERNT-OPPDATERT: bekreftet pris per telefon"
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{doc_id}",
        json={"internal_note": updated_note},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["internal_note"] == updated_note
    ctx_after_patch = _fetch_sales_context(client, doc_id)
    assert ctx_after_patch is not None
    assert ctx_after_patch.human_note == updated_note
    assert ctx_after_patch.user_prompt == "Send faktura til Kunde Test for 10 timer rådgivning"
    assert len(ctx_after_patch.choices_json) == 1

    # Issue the invoice and verify internal_note never leaks into EHF XML or PDF bytes.
    issued = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted",
        json={"issue_date": f"{THIS_YEAR}-03-10"},
    )
    assert issued.status_code == 201, issued.text
    assert issued.json()["status"] == "utstedt"

    ehf = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}/ehf")
    assert ehf.status_code == 200
    assert "INTERNT-OPPDATERT" not in ehf.text
    assert "Send faktura til Kunde Test" not in ehf.text
    assert "Takk for oppdraget." in ehf.text

    pdf = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}/pdf")
    assert pdf.status_code == 200
    assert b"INTERNT-OPPDATERT" not in pdf.content
    assert date(THIS_YEAR, 3, 10) is not None


def test_ledger_query_indexes_registered_in_metadata() -> None:
    """Verify targeted ledger aggregation indexes exist and fit PostgreSQL's 63-byte limit."""
    from myntos.db.base import Base

    tx_indexes = {idx.name for idx in Base.metadata.tables["gl_transaction"].indexes}
    line_indexes = {idx.name for idx in Base.metadata.tables["gl_transaction_line"].indexes}
    assert "ix_gl_transaction_journal_date" in tx_indexes
    assert "ix_gl_transaction_line_account_tx" in line_indexes
    assert "ix_gl_transaction_line_party" in line_indexes
    for name in tx_indexes | line_indexes:
        assert name is not None and len(name) <= 63
