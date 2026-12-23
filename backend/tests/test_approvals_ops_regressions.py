"""Regression tests for Dec 23 review items (#26, #27, and Section 8 operations/tests).

Covers:
- #26: Agent approval TOCTOU fingerprinting for NAV inntektsmelding (plus amount
  display), body-addressed sends, and AST verification that every fingerprinted
  attribute exists on its actual SQLAlchemy ORM model (zero stale ``getattr``).
- #27: Approval card target descriptions for ``/dokumentarkiv/{document_id}``
  (no invoice ID collision), ``/utsendelse/epost/send`` (document kind, number,
  buyer, amount, recipient), ``TimesheetPeriod``, and exhaustive OpenAPI check
  ensuring zero mutating routes fall back to raw English parameter names.
- Section 8: Webhook encryption fallback (legacy plaintext + prior fallback key)
  and ``reencrypt_webhook_secrets(db)``, all 6 ``.env`` settings wired through
  ``Settings``, PostgreSQL ``AUTOCOMMIT`` ``NullPool`` background leader lock,
  idempotency active-request & heartbeat lock protection past 2 minutes,
  ``verify_schema`` ``Numeric(precision, scale)`` comparison (SQLite & Postgres),
  and ``MYNTOS_ENV_FILE=""`` test ``.env`` isolation.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos import main as main_module
from myntos.aarsregnskap.models import AarsregnskapFiling
from myntos.aksjonaer.models import AksjonaerFiling, ShareClass, ShareEvent, Shareholder
from myntos.amelding.models import AmeldingSubmission
from myntos.api.v1 import operator as operator_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import (
    _approval_fingerprints_body,
    _approval_fingerprints_extra,
    _approval_targets_extra,
    approval_fingerprints,
    approval_targets,
    idempotency,
)
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import Settings, active_env_files, get_settings
from myntos.core.doc_mail import get_eea_doc_mail_settings, is_eea_doc_mail_configured
from myntos.db.base import Base
from myntos.db.session import database_engine_kwargs, is_pooled_database_url
from myntos.db.verify_schema import fetch_live_columns, find_schema_drift
from myntos.domain.anlegg.models import FixedAsset, FixedAssetAccountingEvent
from myntos.domain.attestering.models import AttesteringRequest
from myntos.domain.avtaler.models import CompanyContract, PropertyLease
from myntos.domain.bank.models import BankRule, BankStatement, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentInstruction,
    OcrImportFile,
    PaymentBatch,
    PaymentBatchItem,
)
from myntos.domain.bilag.models import Attachment
from myntos.domain.dokumentarkiv.models import CompanyDocument
from myntos.domain.faktura.mass import auto_purring
from myntos.domain.faktura.models import (
    InvoiceReminder,
    RecurringInvoice,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_models import (
    AutoPurringPlan,
    CustomerGroup,
    InvoiceExtraAttachment,
)
from myntos.domain.firmakort.models import CardTransaction, CorporateCard
from myntos.domain.fravaer.models import (
    AbsenceRecord,
    InntektsmeldingDraft,
    NavForespoersel,
    NavSykmelding,
)
from myntos.domain.hr.models import HrContract
from myntos.domain.identity.errors import IdempotencyInProgressError
from myntos.domain.identity.models import IdempotencyRecord
from myntos.domain.koblinger.models import CommerceEvent
from myntos.domain.konsern.models import CompanyGroup
from myntos.domain.laan.models import (
    CompanyLoan,
    CompanyLoanEvent,
    DividendDecision,
    DividendPayout,
)
from myntos.domain.lager.models import PurchaseOrder, PurchaseOrderLine
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
    Party,
    Transaction,
    TransactionLine,
)
from myntos.domain.leverandor.models import (
    SupplierInvoice,
    SupplierPrepayment,
    SupplierPrepaymentApplication,
)
from myntos.domain.lonn.models import (
    CustomPayCode,
    Employee,
    EmployeeBenefit,
    EmployeeDeduction,
    Employment,
    NavRefundClaim,
    PayrollRun,
    PayrollRunLine,
)
from myntos.domain.mottak.autopost_models import SupplierCodingRule
from myntos.domain.mottak.models import IncomingMailDocument
from myntos.domain.mva.models import MvaFiling
from myntos.domain.peppol.models import PeppolIncomingDocument
from myntos.domain.periodisering.models import AccrualSchedule
from myntos.domain.produkter.models import Product
from myntos.domain.reise.models import TravelClaim, TravelClaimItem
from myntos.domain.skatt_ekstra.models import CustomsDeclaration
from myntos.domain.tilbud.models import Quote, QuoteLine
from myntos.domain.timer.models import ProjectRebillExpense, TimeEntry, TimesheetPeriod
from myntos.domain.verdipapirer.models import OwnedSecurity, SecurityTransaction
from myntos.domain.webhooks import service as webhook_service
from myntos.domain.webhooks.errors import WebhookNotAvailableError
from myntos.domain.webhooks.models import WebhookEndpoint
from myntos.integrations.altinn import systemregister
from myntos.integrations.nav import sykepenger
from myntos.integrations.ztl import transport as ztl_transport
from myntos.skattemelding.models import (
    SkattemeldingAttachment,
    SkattemeldingFiling,
    SkattemeldingGrunnlag,
)
from tests.conftest import agent_header, insert_system_user, write
from tests.test_agent_approvals import PDF_BYTES, _approve, _asking, _books
from tests.test_faktura_api import create_draft, issue
from tests.test_fravaer import FNR_YOUNG, _setup_employee

THIS_YEAR = utc_now().year
TODAY = utc_now().date()


# --- #26: Agent approval TOCTOU fingerprinting & ORM attribute verification ----------


def test_inntektsmelding_card_shows_amount_and_blocks_toctou_income_swap(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inntektsmelding approval card shows monthly income and blocks post-hold edits (409)."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "test-mp-client")
    monkeypatch.setenv("MASKINPORTEN_JWK", '{"kty":"RSA","kid":"k1"}')
    get_settings.cache_clear()

    books = _books(client)
    cid = books["id"]
    insert_system_user(
        client,
        cid,
        resources=(systemregister.NAV_SYKEPENGER_INNTEKTSMELDING_RESOURCE,),
        external_ref="myntos-toctou-nav",
    )
    emp_id = _setup_employee(
        client,
        cid,
        full_name="Kari Nordmann",
        fnr=FNR_YOUNG,
        monthly_salary="50000.00",
    )
    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-04-01",
            "overridden_monthly_income": "50000.00",
            "employer_requests_refund": True,
            "refund_amount_monthly": "50000.00",
            "nav_forespoersel_id": "11111111-2222-4333-8444-555555555501",
            "contact_phone": "40000000",
        },
    )
    assert draft_resp.status_code == 201, draft_resp.text
    draft_id = draft_resp.json()["id"]

    # Agent key with full scopes still waits on key_send.
    key_hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    held = client.post(
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/send",
        json={},
        headers=key_hdr,
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    assert any("Kari Nordmann" in line and "50 000,00 kr" in line for line in card["target"])
    assert any("refusjon 50 000,00 kr/mnd" in line for line in card["target"])

    # Agent mutates monthly income from 50 000 kr to 150 000 kr after the card was created.
    mutated = client.patch(
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}",
        json={"overridden_monthly_income": "150000.00", "refund_amount_monthly": "150000.00"},
        headers=key_hdr,
    )
    assert mutated.status_code == 200, mutated.text

    # Card warns and approval refuses with 409 approval_target_changed (NAV is never called).
    card_after = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    assert any(
        "endret etter at forespørselen ble opprettet" in line for line in card_after["target"]
    )

    nav_called = False

    def _forbid_nav(_req: httpx.Request) -> httpx.Response:
        nonlocal nav_called
        nav_called = True
        return httpx.Response(201, json={"innsendingId": "should-not-happen"})

    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_forbid_nav)),
    )

    refused = _approve(client, cid, approval_id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"
    assert not nav_called


def test_approval_fingerprints_all_attributes_exist_on_real_orm_models() -> None:
    """Every attribute snapshotted across fingerprint modules must exist on its real ORM model."""
    modules_and_maps: list[tuple[Any, dict[tuple[str, str], type[Any]]]] = [
        (
            approval_fingerprints,
            {
                ("_snap_sales_document", "doc"): SalesDocument,
                ("_snap_sales_document", "line"): SalesDocumentLine,
                ("_snap_sales_document", "att"): InvoiceExtraAttachment,
                ("_snap_quote", "quote"): Quote,
                ("_snap_quote", "line"): QuoteLine,
                ("_snap_supplier_invoice", "inv"): SupplierInvoice,
                ("_snap_payroll_run", "run"): PayrollRun,
                ("_snap_payroll_run", "line"): PayrollRunLine,
                ("_snap_claim", "nav"): NavRefundClaim,
                ("_snap_claim", "claim"): TravelClaim,
                ("_snap_claim", "item"): TravelClaimItem,
                ("_snap_voucher", "voucher"): Transaction,
                ("_snap_voucher", "line"): TransactionLine,
                ("_snap_recurring_invoice", "tpl"): RecurringInvoice,
                ("_snap_reminder", "reminder"): InvoiceReminder,
                ("_snap_bank_payment_instruction", "instr"): BankPaymentInstruction,
                ("_snap_bank_line", "line"): BankStatementLine,
                ("_snap_incoming_mail", "doc"): IncomingMailDocument,
                ("_snap_incoming_invoice", "doc"): PeppolIncomingDocument,
                ("_snap_party", "party"): Party,
                ("_snap_asset", "asset"): FixedAsset,
                ("_snap_loan", "loan"): CompanyLoan,
                ("_snap_loan_event", "event"): CompanyLoanEvent,
                ("_snap_dividend", "dec"): DividendDecision,
                ("_snap_dividend_payout", "payout"): DividendPayout,
                ("_snap_accrual_schedule", "schedule"): AccrualSchedule,
                ("_snap_attestering_request", "req"): AttesteringRequest,
                ("_snap_time_entry", "entry"): TimeEntry,
                ("_snap_rebill_expense", "expense"): ProjectRebillExpense,
            },
        ),
        (
            _approval_fingerprints_extra,
            {
                ("snap_company_document", "doc"): CompanyDocument,
                ("snap_inntektsmelding_draft", "draft"): InntektsmeldingDraft,
                ("_snap_filing", "melding"): SkattemeldingFiling,
                ("_snap_filing", "filing"): MvaFiling,
                ("_snap_aarsregnskap_filing", "filing"): AarsregnskapFiling,
                ("_snap_amelding", "sub"): AmeldingSubmission,
                ("_snap_aksjonaer_filing", "filing"): AksjonaerFiling,
                ("_snap_absence", "row"): AbsenceRecord,
                ("_snap_corporate_card", "row"): CorporateCard,
                ("_snap_card_transaction", "row"): CardTransaction,
                ("_snap_customs_declaration", "row"): CustomsDeclaration,
                ("_snap_ocr_file", "row"): OcrImportFile,
                ("_snap_payment_batch", "row"): PaymentBatch,
                ("_snap_payment_batch", "item"): PaymentBatchItem,
                ("_snap_timesheet_period", "row"): TimesheetPeriod,
                ("_snap_timesheet_period", "e"): TimeEntry,
                ("_snap_purchase_order", "row"): PurchaseOrder,
                ("_snap_purchase_order", "line"): PurchaseOrderLine,
                ("_snap_supplier_prepayment", "row"): SupplierPrepayment,
                ("_snap_prepayment_application", "row"): SupplierPrepaymentApplication,
                ("_snap_security", "sec"): OwnedSecurity,
                ("_snap_event", "ev"): FixedAssetAccountingEvent,
                ("_snap_event", "cev"): CommerceEvent,
                ("_snap_event", "stx"): SecurityTransaction,
                ("_snap_event", "sev"): ShareEvent,
                ("_snap_rule", "row"): SupplierCodingRule,
                ("_snap_rule", "brule"): BankRule,
                ("_snap_group", "cg"): CustomerGroup,
                ("_snap_group", "kg"): CompanyGroup,
                ("_snap_attachment", "att"): Attachment,
                ("_snap_attachment", "extra"): InvoiceExtraAttachment,
                ("_snap_attachment", "skatt_att"): SkattemeldingAttachment,
                ("_snap_employee", "emp"): Employee,
                ("_snap_employment", "employment"): Employment,
                ("_snap_employee_benefit", "row"): EmployeeBenefit,
                ("_snap_employee_deduction", "row"): EmployeeDeduction,
                ("_snap_pay_code", "row"): CustomPayCode,
                ("_snap_property_lease", "row"): PropertyLease,
                ("_snap_contract", "hr_row"): HrContract,
                ("_snap_contract", "row"): CompanyContract,
                ("_snap_product", "prod"): Product,
                ("_snap_connected_account", "acct"): BankConnectedAccount,
                ("_snap_bank_consent", "consent"): BankConsent,
                ("_snap_bank_statement", "stmt"): BankStatement,
                ("_snap_company_bank_account", "row"): CompanyBankAccount,
                ("_snap_nav_sykmelding", "row"): NavSykmelding,
                ("_snap_nav_forespoersel", "row"): NavForespoersel,
            },
        ),
        (
            _approval_fingerprints_body,
            {
                ("_snap_payslip_line", "row"): PayrollRunLine,
                ("compute_body_snapshots", "grunnlag"): SkattemeldingGrunnlag,
                ("compute_body_snapshots", "sc"): ShareClass,
                ("compute_body_snapshots", "h"): Shareholder,
                ("compute_body_snapshots", "e"): ShareEvent,
                ("compute_body_snapshots", "plan"): AutoPurringPlan,
                ("compute_body_snapshots", "d"): SalesDocument,
            },
        ),
    ]

    for mod, var_to_model in modules_and_maps:
        tree = ast.parse(inspect.getsource(mod))
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not (
                node.name.startswith(("_snap_", "snap_")) or node.name == "compute_body_snapshots"
            ):
                continue
            for sub in ast.walk(node):
                # Never use silent getattr(..., None) on ORM models in snapshotters.
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Name)
                    and sub.func.id == "getattr"
                ):
                    pytest.fail(
                        f"{mod.__name__}.{node.name} uses getattr() instead of verified "
                        "direct ORM attribute access"
                    )
                if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name):
                    model_cls = var_to_model.get((node.name, sub.value.id))
                    if model_cls is not None:
                        assert hasattr(model_cls, sub.attr), (
                            f"{mod.__name__}.{node.name}: {sub.value.id}.{sub.attr} does not "
                            f"exist on {model_cls.__name__}"
                        )


def test_fixed_asset_and_party_toctou_fingerprints_detect_real_model_edits(
    client: TestClient,
) -> None:
    """Editing FixedAsset.cost or Party.default_buyer_reference flips the target fingerprint."""
    books = _books(client)
    cid = books["id"]
    ask_write = _asking(client, cid, post="all")
    writer = agent_header(client, cid, scopes=("read", "write", "post"))

    # Create a party and hold a PATCH on it, then edit default_buyer_reference directly.
    party = client.post(
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Testkunde AS", "default_buyer_reference": "REF-1"},
        headers=writer,
    )
    assert party.status_code == 201, party.text
    party_pk = party.json()["id"]

    held_party = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_pk}",
        json={"name": "Nytt Navn AS"},
        headers=ask_write,
    )
    assert held_party.status_code == 202, held_party.text
    party_approval_id = held_party.json()["approval_id"]

    # Mutate party's default_buyer_reference while approval waits.
    edit_party = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_pk}",
        json={"name": "Testkunde AS", "default_buyer_reference": "REF-2"},
        headers=writer,
    )
    assert edit_party.status_code == 200, edit_party.text

    refused_party = _approve(client, cid, party_approval_id)
    assert refused_party.status_code == 409, refused_party.text
    assert refused_party.json()["code"] == "approval_target_changed"

    # Create a fixed asset and hold a disposal on it, then edit its real `cost` column.
    asset = client.post(
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Firmabil",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": f"{THIS_YEAR}-01-15",
            "cost": "100000.00",
        },
        headers=writer,
    )
    assert asset.status_code == 201, asset.text
    asset_id = asset.json()["id"]

    held_asset = client.post(
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/avgang",
        json={"disposed_on": f"{THIS_YEAR}-06-01", "disposal_proceeds": "80000.00"},
        headers=ask_write,
    )
    assert held_asset.status_code == 202, held_asset.text
    asset_approval_id = held_asset.json()["approval_id"]

    edit_asset = client.patch(
        f"/api/v1/companies/{cid}/anlegg/{asset_id}",
        json={"cost": "250000.00"},
        headers=writer,
    )
    assert edit_asset.status_code == 200, edit_asset.text

    refused_asset = _approve(client, cid, asset_approval_id)
    assert refused_asset.status_code == 409, refused_asset.text
    assert refused_asset.json()["code"] == "approval_target_changed"

    # Create a cashflow voucher, hold a reversal, then reverse it first -> stale approval gets 409.
    voucher = client.post(
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-14",
            "gross_amount": "1250.00",
            "description": "Kontorrekvisita",
        },
        headers=writer,
    )
    assert voucher.status_code == 201, voucher.text
    voucher_id = voucher.json()["id"]

    held_rev = client.post(
        f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal",
        json={"reason": "Feilføring"},
        headers=ask_write,
    )
    assert held_rev.status_code == 202, held_rev.text
    rev_approval_id = held_rev.json()["approval_id"]

    reversed_first = client.post(
        f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal",
        json={"reason": "Allerede reversert"},
        headers=writer,
    )
    assert reversed_first.status_code == 201, reversed_first.text

    refused_rev = _approve(client, cid, rev_approval_id)
    assert refused_rev.status_code == 409, refused_rev.text
    assert refused_rev.json()["code"] == "approval_target_changed"


def test_every_key_send_route_with_path_params_has_dedicated_snapshotter(
    client: TestClient,
) -> None:
    """Every mutating key_send route's path parameters must be covered by _SNAPSHOTTERS."""
    schema = client.app.openapi()  # type: ignore[attr-defined]
    missing: list[str] = []
    for path, methods in schema["paths"].items():
        params = [p for p in re.findall(r"\{([^/{}]+)\}", path) if p != "company_id"]
        for method, op in methods.items():
            if method.upper() == "GET":
                continue
            if op.get("x-myntos-key-send") is True:
                for p in params:
                    if p not in approval_fingerprints._SNAPSHOTTERS:
                        missing.append(f"{method.upper()} {path} -> {p}")
    assert missing == [], f"Unsnapped key_send params: {missing}"


# --- #27: Approval card target descriptions ------------------------------------------


def test_dokumentarkiv_delete_card_describes_archive_document_not_draft_invoice(
    client: TestClient,
) -> None:
    """Deleting dokumentarkiv/{id} must describe the archive file, never an invoice with same id."""
    books = _books(client)
    cid = books["id"]
    ask_write = _asking(client, cid, post="all")
    writer = agent_header(client, cid, scopes=("read", "write", "post"))

    draft = create_draft(client, cid)
    uploaded = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dokumentarkiv",
        files={"file": ("styreprotokoll-2026.pdf", PDF_BYTES, "application/pdf")},
        data={"title": "Styreprotokoll 2026"},
    )
    assert uploaded.status_code == 201, uploaded.text
    archive_id = uploaded.json()["id"]
    # Both rows start at id=1 in a fresh SQLite DB, reproducing the exact collision.
    assert draft["id"] == archive_id

    held = client.delete(
        f"/api/v1/companies/{cid}/dokumentarkiv/{archive_id}",
        headers=ask_write,
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    joined = " ".join(card["target"])
    assert "Styreprotokoll 2026" in joined
    assert "dokumentarkivet" in joined
    assert "Utkast til faktura" not in joined

    # Renaming the archive document while approval waits triggers TOCTOU 409!
    renamed = client.patch(
        f"/api/v1/companies/{cid}/dokumentarkiv/{archive_id}",
        json={"title": "Viktig aksjonæravtale"},
        headers=writer,
    )
    assert renamed.status_code == 200, renamed.text

    refused = _approve(client, cid, approval_id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"


def test_document_email_send_card_displays_document_kind_number_buyer_and_amount(
    client: TestClient,
) -> None:
    """POST .../utsendelse/epost/send approval cards show which document is being sent."""
    books = _books(client)
    cid = books["id"]
    key_hdr = agent_header(client, cid, scopes=("read", "write", "post"))

    draft = create_draft(client, cid)
    issued_resp = issue(client, cid, draft["id"])
    assert issued_resp.status_code == 201, issued_resp.text
    issued = issued_resp.json()

    held = client.post(
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        headers=key_hdr,
        json={
            "document_kind": "faktura",
            "document_ref_id": issued["id"],
            "recipient_email": "faktura@mottaker.no",
        },
    )
    assert held.status_code == 202, held.text
    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{held.json()['approval_id']}").json()
    assert len(card["target"]) == 1
    line = card["target"][0]
    assert f"Faktura nr. {issued['document_number']}" in line
    assert issued["buyer_name"] in line
    assert "18 750,00 kr" in line
    assert "faktura@mottaker.no" in line


def test_timesheet_period_and_all_mutating_routes_have_norwegian_target_descriptions(
    client: TestClient,
) -> None:
    """No mutating agent route may fall back to raw English snake_case like ``period_id``."""
    schema = client.app.openapi()  # type: ignore[attr-defined]
    uncovered: list[str] = []
    for path, methods in sorted(schema["paths"].items()):
        params = [p for p in re.findall(r"\{([^/{}]+)\}", path) if p != "company_id"]
        for method, op in methods.items():
            scope = op.get("x-myntos-key-scope")
            is_send = op.get("x-myntos-key-send") is True
            if scope not in ("write", "post") and not is_send:
                continue
            for p in params:
                handled = (
                    p in approval_targets._DESCRIBE
                    or p in approval_targets._NAMED
                    or _approval_targets_extra.describe_non_numeric_param(p, "sample", path)
                    is not None
                )
                if not handled:
                    uncovered.append(f"{method.upper()} {path} -> {p}")
    assert uncovered == [], f"Routes with raw parameter fallbacks: {uncovered}"

    # Verify a real TimesheetPeriod renders a Norwegian summary (never "period_id med nummer").
    books = _books(client)
    cid = books["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def _seed_and_describe() -> list[str]:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            period = TimesheetPeriod(
                company_id=cid,
                period_start=date(THIS_YEAR, 3, 2),
                period_end=date(THIS_YEAR, 3, 8),
                status="innsendt",
            )
            db.add(period)
            await db.flush()
            result = await approval_targets.describe(
                db,
                client.app,
                company,
                "POST",
                f"/api/v1/companies/{cid}/timer/timelister/perioder/{period.id}/godkjenn",
            )
            await db.commit()
            return result

    lines = client.portal.call(_seed_and_describe)
    assert len(lines) == 1
    assert "Timelisteperioden 02.03." in lines[0]
    assert "period_id" not in lines[0]


# --- Section 8: Webhook encryption key fallback & reencrypt_webhook_secrets ----------


@pytest.mark.asyncio
async def test_webhook_secret_fallback_for_plaintext_and_prior_key_plus_reencrypt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enabling WEBHOOK_ENCRYPTION_KEY keeps prior fallback & plaintext secrets readable."""
    totp_key = Fernet.generate_key().decode("ascii")
    dedicated_key = Fernet.generate_key().decode("ascii")

    # 1. Seal a secret when only TOTP_ENCRYPTION_KEY was configured.
    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", totp_key)
    monkeypatch.setenv("WEBHOOK_ENCRYPTION_KEY", "")
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", "")
    get_settings.cache_clear()

    secret_from_totp = webhook_service.generate_signing_secret()
    sealed_with_totp = webhook_service.seal_secret(secret_from_totp)

    # 2. Now enable dedicated WEBHOOK_ENCRYPTION_KEY on the existing installation.
    monkeypatch.setenv("WEBHOOK_ENCRYPTION_KEY", dedicated_key)
    get_settings.cache_clear()

    # Fallback key ciphertext still decrypts cleanly.
    assert webhook_service.open_secret(sealed_with_totp) == secret_from_totp

    # Legacy plaintext whsec_... bytes also read cleanly without crashing.
    legacy_plain = "whsec_legacy_plaintext_secret_0123456789"
    assert webhook_service.open_secret(legacy_plain.encode("ascii")) == legacy_plain

    # Unknown Fernet key / tampered ciphertext STILL fails closed!
    unknown_key_blob = Fernet(Fernet.generate_key()).encrypt(b"whsec_from_unknown_key_1234")
    with pytest.raises(WebhookNotAvailableError):
        webhook_service.open_secret(unknown_key_blob)

    # 3. Run reencrypt_webhook_secrets(db) against an isolated SQLite DB.
    db_path = tmp_path / "webhook-reencrypt.db"
    sync_engine = sa.create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(sync_engine)
    sync_engine.dispose()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as db:
            from myntos.domain.identity.models import Organization

            org = Organization(slug="wh-reenc-org", name="WH Org")
            db.add(org)
            await db.flush()
            company = Company(organization_id=org.id, orgnr="910000004", name="WH Reenc AS")
            db.add(company)
            await db.flush()

            ep_totp = WebhookEndpoint(
                company_id=company.id,
                name="From TOTP",
                url="https://hooks.example.com/totp",
                events=["faktura.utstedt"],
                secret_encrypted=sealed_with_totp,
                secret_prefix=secret_from_totp[:10],
                active=True,
            )
            ep_plain = WebhookEndpoint(
                company_id=company.id,
                name="Legacy Plaintext",
                url="https://hooks.example.com/plain",
                events=["bilag.bokfort"],
                secret_encrypted=legacy_plain.encode("ascii"),
                secret_prefix=legacy_plain[:10],
                active=True,
            )
            db.add_all([ep_totp, ep_plain])
            await db.commit()

        async with factory() as db:
            first_pass = await webhook_service.reencrypt_webhook_secrets(db)
            await db.commit()
            assert first_pass.scanned == 2
            assert first_pass.already_current == 0
            assert first_pass.reencrypted == 2

        # Second pass is a no-op (both rows are now sealed under WEBHOOK_ENCRYPTION_KEY).
        async with factory() as db:
            second_pass = await webhook_service.reencrypt_webhook_secrets(db)
            assert second_pass.scanned == 2
            assert second_pass.already_current == 2
            assert second_pass.reencrypted == 0

        # Removing TOTP_ENCRYPTION_KEY still decrypts both rows directly under dedicated_key!
        monkeypatch.setenv("TOTP_ENCRYPTION_KEY", "")
        get_settings.cache_clear()
        async with factory() as db:
            rows = list(await db.scalars(select(WebhookEndpoint).order_by(WebhookEndpoint.id)))
            assert webhook_service.open_secret(rows[0].secret_encrypted) == secret_from_totp
            assert webhook_service.open_secret(rows[1].secret_encrypted) == legacy_plain
    finally:
        await engine.dispose()
        get_settings.cache_clear()


# --- Section 8: All 6 .env settings wired through Settings ---------------------------


def test_all_six_dotenv_settings_are_read_from_env_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All 6 settings previously read from os.environ now load cleanly from .env."""
    watcher_file = tmp_path / "watcher_state.json"
    watcher_file.write_text(json.dumps({"errors": {"myntos#1": {"state": "blocked"}}}), "utf-8")

    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "DB_POOL_SIZE=17",
                "DB_POOL_MAX_OVERFLOW=29",
                "DB_POOL_TIMEOUT_SECONDS=45",
                "DB_POOL_RECYCLE_SECONDS=180",
                "DB_DISABLE_STATEMENT_CACHE=true",
                "MYNTOS_BACKGROUND_TASKS=never",
                f"ERROR_WATCHER_STATE_FILE={watcher_file}",
                "ZTL_ENVIRONMENT=sandbox",
                "ZTL_TEST_CLIENT_ID=ztl-cid",
                "ZTL_TEST_SECRET=ztl-sec",
                "ZTL_ONBOARDING_BASE_URL=https://onboarding.dotenv.example",
                "AUTO_PURRING_SWEEP_INTERVAL_SECONDS=900",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    for key in (
        "DB_POOL_SIZE",
        "DB_POOL_MAX_OVERFLOW",
        "DB_POOL_TIMEOUT_SECONDS",
        "DB_POOL_RECYCLE_SECONDS",
        "DB_DISABLE_STATEMENT_CACHE",
        "MYNTOS_BACKGROUND_TASKS",
        "ERROR_WATCHER_STATE_FILE",
        "ZTL_ENVIRONMENT",
        "ZTL_TEST_CLIENT_ID",
        "ZTL_TEST_SECRET",
        "ZTL_CLIENT_ID",
        "ZTL_CLIENT_SECRET",
        "ZTL_SECRET",
        "ZTL_ONBOARDING_BASE_URL",
        "AUTO_PURRING_SWEEP_INTERVAL_SECONDS",
    ):
        monkeypatch.delenv(key, raising=False)

    monkeypatch.setenv("MYNTOS_ENV_FILE", str(env_file))
    monkeypatch.setitem(Settings.model_config, "env_file", (env_file,))
    get_settings.cache_clear()

    try:
        kwargs = database_engine_kwargs("postgresql+asyncpg://u:p@db.internal:5432/app")
        assert kwargs["pool_size"] == 17
        assert kwargs["max_overflow"] == 29
        assert kwargs["pool_timeout"] == 45
        assert kwargs["pool_recycle"] == 180
        assert kwargs["connect_args"] == {"statement_cache_size": 0}
        assert is_pooled_database_url("postgresql+asyncpg://u:p@db.internal:5432/app") is True

        assert main_module._background_tasks_mode() == "never"

        state = operator_api._load_watcher_state()
        assert state is not None
        assert state["errors"]["myntos#1"]["state"] == "blocked"

        creds = ztl_transport.resolve_credentials()
        assert creds is not None
        assert creds.onboarding_base_url == "https://onboarding.dotenv.example"

        assert auto_purring._auto_purring_sweep_interval_seconds() == 900
    finally:
        get_settings.cache_clear()


# --- Section 8: Background leader advisory lock --------------------------------------


@pytest.mark.asyncio
async def test_background_leader_lock_uses_autocommit_nullpool_and_cleans_up_on_all_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Advisory lock uses dedicated AUTOCOMMIT NullPool connection and never leaks on error."""
    monkeypatch.setenv("MYNTOS_BACKGROUND_TASKS", "auto")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db.internal:5432/app")
    monkeypatch.delenv("DB_DISABLE_STATEMENT_CACHE", raising=False)
    get_settings.cache_clear()

    created_calls: list[dict[str, Any]] = []

    def _make_stub_engine(*, acquire_result: bool | Exception) -> MagicMock:
        conn = MagicMock()
        conn.execution_options = AsyncMock(return_value=conn)
        if isinstance(acquire_result, Exception):
            conn.scalar = AsyncMock(side_effect=acquire_result)
        else:
            conn.scalar = AsyncMock(return_value=acquire_result)
        conn.execute = AsyncMock()
        conn.close = AsyncMock()

        eng = MagicMock()
        eng.connect = AsyncMock(return_value=conn)
        eng.dispose = AsyncMock()
        eng._stub_conn = conn
        return eng

    # 1. Acquired -> holds AUTOCOMMIT connection; close() unlocks, closes, disposes once.
    eng_ok = _make_stub_engine(acquire_result=True)

    def _fake_create_ok(url: str, **kwargs: Any) -> Any:
        created_calls.append({"url": url, "kwargs": kwargs})
        return eng_ok

    monkeypatch.setattr(main_module, "create_async_engine", _fake_create_ok)
    ok, handle = await main_module._acquire_background_leader_lock(use_real_engine=True)
    assert ok is True
    assert handle is not None
    assert created_calls[-1]["kwargs"]["poolclass"] is NullPool
    eng_ok._stub_conn.execution_options.assert_awaited_once_with(isolation_level="AUTOCOMMIT")
    await handle.close()
    await handle.close()  # idempotent
    eng_ok._stub_conn.execute.assert_awaited_once()
    eng_ok._stub_conn.close.assert_awaited_once()
    eng_ok.dispose.assert_awaited_once()

    # 2. Not acquired -> immediately closes connection and disposes engine.
    eng_busy = _make_stub_engine(acquire_result=False)
    monkeypatch.setattr(main_module, "create_async_engine", lambda _u, **_kw: eng_busy)
    ok_busy, handle_busy = await main_module._acquire_background_leader_lock(use_real_engine=True)
    assert ok_busy is False
    assert handle_busy is None
    eng_busy._stub_conn.close.assert_awaited_once()
    eng_busy.dispose.assert_awaited_once()

    # 3. Exception during scalar() -> closes connection and disposes engine (no leak!).
    eng_err = _make_stub_engine(acquire_result=RuntimeError("pg down"))
    monkeypatch.setattr(main_module, "create_async_engine", lambda _u, **_kw: eng_err)
    ok_err, handle_err = await main_module._acquire_background_leader_lock(use_real_engine=True)
    assert ok_err is True
    assert handle_err is None
    eng_err._stub_conn.close.assert_awaited_once()
    eng_err.dispose.assert_awaited_once()


# --- Section 8: Idempotency lock TTL > 2 minutes & heartbeat -------------------------


@pytest.mark.asyncio
async def test_idempotency_active_request_survives_past_two_minutes_and_renews_heartbeat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Actively running idempotent requests cannot be re-executed concurrently past 2 minutes."""
    assert idempotency.STALE_LOCK_AFTER.total_seconds() > 120

    db_path = tmp_path / "idem-lock.db"
    sync_engine = sa.create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(sync_engine)
    sync_engine.dispose()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr(idempotency, "LOCK_HEARTBEAT_INTERVAL", timedelta(milliseconds=30))
    monkeypatch.setattr(idempotency, "_session_factory", lambda _req: sessions)

    def _fake_request(body: bytes = b'{"x":1}') -> Any:
        req = MagicMock()
        req.headers = {"Idempotency-Key": "long-running-op-1", "content-type": "application/json"}
        req.method = "POST"
        req.url.path = "/api/v1/companies/1/parties"
        req.url.query = ""
        req.body = AsyncMock(return_value=body)
        req.state = MagicMock()
        return req

    try:
        req1 = _fake_request()
        await idempotency.claim_or_replay(req1, actor_key="user:1", company_scope=1)
        pending = req1.state.idempotency_pending
        assert isinstance(pending, idempotency.PendingIdempotency)
        assert pending.record_id in idempotency._ACTIVE_IN_PROGRESS_IDS

        # Artificially backdate created_at by 30 minutes (well past STALE_LOCK_AFTER).
        old_ts = utc_now() - timedelta(minutes=30)
        async with sessions() as db:
            rec = await db.get(IdempotencyRecord, pending.record_id)
            assert rec is not None
            rec.created_at = old_ts
            await db.commit()

        # Because the request is actively executing locally, a concurrent retry MUST still get 409!
        with pytest.raises(IdempotencyInProgressError):
            await idempotency.claim_or_replay(_fake_request(), actor_key="user:1", company_scope=1)

        # Wait briefly for the background heartbeat task to renew created_at in the DB.
        await asyncio.sleep(0.1)
        async with sessions() as db:
            refreshed = await db.get(IdempotencyRecord, pending.record_id)
            assert refreshed is not None
            assert as_utc(refreshed.created_at) > old_ts + timedelta(minutes=25)

        # Completing the claim stops the heartbeat and removes the active lock.
        await idempotency._complete_claim(
            pending,
            status_code=201,
            content_type="application/json",
            location=None,
            body=b'{"id":1}',
        )
        assert pending.record_id not in idempotency._ACTIVE_IN_PROGRESS_IDS
        assert pending.heartbeat is not None and pending.heartbeat.done()
    finally:
        await engine.dispose()


# --- Section 8: verify_schema Numeric(precision, scale) comparison -------------------


def test_verify_schema_catches_narrower_numeric_columns_sqlite_and_postgres() -> None:
    """verify_schema detects narrower Numeric(precision, scale) on both SQLite and PostgreSQL."""
    meta = sa.MetaData()
    sa.Table(
        "money_sample",
        meta,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("amount", sa.Numeric(38, 2), nullable=False),
        sa.Column("rate", sa.Numeric(10, 4), nullable=False),
    )

    engine = sa.create_engine("sqlite://")
    try:
        # 1. Exact Numeric(38, 2) and Numeric(10, 4) passes cleanly.
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "CREATE TABLE money_sample ("
                    "id INTEGER NOT NULL PRIMARY KEY, "
                    "amount NUMERIC(38, 2) NOT NULL, "
                    "rate NUMERIC(10, 4) NOT NULL)"
                )
            )
        with engine.connect() as conn:
            ok_drift = find_schema_drift(conn, meta)
            assert ok_drift.ok, ok_drift.format_report()
            assert ok_drift.type_mismatches == ()

        # 2. Narrower precision (14, 2) and narrower scale (10, 2) are both caught!
        with engine.begin() as conn:
            conn.execute(sa.text("DROP TABLE money_sample"))
            conn.execute(
                sa.text(
                    "CREATE TABLE money_sample ("
                    "id INTEGER NOT NULL PRIMARY KEY, "
                    "amount NUMERIC(14, 2) NOT NULL, "
                    "rate NUMERIC(10, 2) NOT NULL)"
                )
            )
        with engine.connect() as conn:
            bad_drift = find_schema_drift(conn, meta)
            assert not bad_drift.ok
            assert any(
                "money_sample.amount" in item and "Numeric(14, 2)" in item
                for item in bad_drift.type_mismatches
            )
            assert any(
                "money_sample.rate" in item and "Numeric(10, 2)" in item
                for item in bad_drift.type_mismatches
            )
            assert "Numeric precision/scale mismatches" in bad_drift.format_report()
    finally:
        engine.dispose()

    # 3. PostgreSQL information_schema parsing ignores integers and catches narrow numeric.
    pg_rows = [
        ("money_sample", "id", "NO", None, "integer", 32, 0),
        ("money_sample", "amount", "NO", None, "numeric", 14, 2),
        ("money_sample", "rate", "NO", None, "numeric", 10, 4),
    ]
    fake_pg = MagicMock()
    fake_pg.dialect.name = "postgresql"
    fake_pg.execute.return_value.all.return_value = pg_rows

    live_pg = fetch_live_columns(fake_pg)
    assert live_pg["money_sample"]["id"].numeric_precision is None
    assert live_pg["money_sample"]["amount"].numeric_precision == 14
    assert live_pg["money_sample"]["amount"].numeric_scale == 2

    pg_drift = find_schema_drift(fake_pg, meta)
    assert not pg_drift.ok
    assert len(pg_drift.type_mismatches) == 1
    assert "money_sample.amount" in pg_drift.type_mismatches[0]


# --- Section 8: Test .env isolation --------------------------------------------------


def test_myntos_env_file_empty_string_disables_dotenv_discovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setting ``MYNTOS_ENV_FILE=""`` prevents Settings and doc_mail from reading any ``.env``."""
    fake_env = tmp_path / ".env"
    fake_env.write_text(
        "EEA_DOC_MAIL_SMTP_HOST=smtp.should-not-load.example\n"
        "EEA_DOC_MAIL_SMTP_FROM=faktura@should-not-load.example\n"
        "DB_POOL_SIZE=99\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MYNTOS_ENV_FILE", "")
    monkeypatch.delenv("EEA_DOC_MAIL_SMTP_HOST", raising=False)
    monkeypatch.delenv("EEA_DOC_MAIL_SMTP_FROM", raising=False)
    monkeypatch.delenv("DB_POOL_SIZE", raising=False)
    # Even if Settings.model_config["env_file"] has NOT been blanked yet (import time!),
    # MYNTOS_ENV_FILE="" returns zero env files so nothing on disk is read.
    monkeypatch.setitem(Settings.model_config, "env_file", (fake_env,))
    get_settings.cache_clear()

    assert active_env_files() == ()
    assert get_settings().db_pool_size == 10
    assert not is_eea_doc_mail_configured(get_eea_doc_mail_settings())

    # Verify conftest.py sets MYNTOS_ENV_FILE before any myntos.* import.
    conftest_path = Path(__file__).resolve().parent / "conftest.py"
    conftest_src = conftest_path.read_text(encoding="utf-8")
    env_pos = conftest_src.index('os.environ.setdefault("MYNTOS_ENV_FILE", "")')
    first_myntos_import = conftest_src.index("from myntos")
    assert env_pos < first_myntos_import
