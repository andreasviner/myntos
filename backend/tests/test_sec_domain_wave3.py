"""Wave 3 security, concurrency/deadlock, GDPR, HR, ILIKE, and Rule 13 regressions."""

from __future__ import annotations

import inspect
import time
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.anlegg import regnskapsmessig
from myntos.domain.avtaler import service as avtaler_service
from myntos.domain.bank import pain001
from myntos.domain.bank.errors import OpenBankingNotFoundError
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentInstruction,
    OcrImportFile,
)
from myntos.domain.crm import service as crm_service
from myntos.domain.faktura import kid as faktura_kid
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.hr import service as hr_service
from myntos.domain.hr.errors import HrContractStateError
from myntos.domain.hr.models import HrContractStatus, HrContractType
from myntos.domain.identity import _erasure_checks as erasure_checks
from myntos.domain.identity import erasure as erasure_service
from myntos.domain.identity.models import User
from myntos.domain.lager.service import purchase_orders as lager_po
from myntos.domain.lager.service import stocktake as lager_stocktake
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger import vouchers as vouchers_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount, PartyType
from myntos.domain.leverandor import prepayments as leverandor_prepayments
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.lonn.models import Employee
from myntos.domain.lonn.service import posting as lonn_posting
from myntos.domain.mottak import service as mottak_service
from myntos.domain.operator import stats as operator_stats
from myntos.domain.produkter import service as produkter_service
from myntos.domain.reise.service import drafts as reise_drafts
from myntos.domain.skatt_ekstra.models import CustomsDeclaration
from myntos.domain.tilbud import service as tilbud_service
from myntos.integrations import open_banking, ztl_service
from myntos.integrations.skatteetaten.amelding import pdf_parser as amelding_pdf_parser
from myntos.saft import printout as saft_printout
from tests.conftest import register, write
from tests.test_kontoplan import in_app


def _setup_company(client: TestClient, *, email: str, orgnr: str) -> tuple[int, int]:
    reg = register(client, email, full_name="Wave Tre")
    user_id = int(reg["user"]["id"] if isinstance(reg.get("user"), dict) else reg["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    co = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "name": "Wave Tre Test AS",
            "orgnr": orgnr,
            "organisation_form": "AS",
            "vat_registered": True,
            "first_financial_year": 2026,
        },
    )
    assert co.status_code == 201, co.text
    return user_id, int(co.json()["id"])


# --- Item 5: Linear-time ReDoS guard on A-melding PDF parser -------------------------


def test_amelding_pdf_amount_regex_linear_on_adversarial_spaces() -> None:
    """25 KB of spaces after a label must parse in linear time (<0.5s), never quadratic."""
    adversarial = (
        "Avstemmingsrapport A07\n"
        "Kalendermåned: 2026-03\n"
        "Sum arbeidsgiveravgift" + (" " * 25_000) + "X\n"
    )
    t0 = time.monotonic()
    parsed_bad = amelding_pdf_parser.parse_amelding_pdf_text(adversarial)
    elapsed_bad = time.monotonic() - t0
    assert elapsed_bad < 0.5, f"Quadratic backtracking detected: {elapsed_bad:.2f}s"
    assert parsed_bad.sum_aga == Decimal("0.00")

    legit = (
        "Avstemmingsrapport A07\n"
        "Kalendermåned: 2026-03\n"
        "Sum arbeidsgiveravgift      12 345,50 kr\n"
        "Sum forskuddstrekk          - 4 500,00 NOK\n"
    )
    parsed_ok = amelding_pdf_parser.parse_amelding_pdf_text(legit)
    assert parsed_ok.sum_aga == Decimal("12345.50")
    assert parsed_ok.sum_forskuddstrekk == Decimal("4500.00")


# --- Item 6: saft/printout.py RLIMIT_CPU matches 120s timeout budget ----------------


def test_saft_printout_main_passes_full_cpu_timeout_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """printout._main() must forward int(_CHILD_TIMEOUT_SECONDS) to apply_media_worker_limits."""
    captured: dict[str, Any] = {}

    def _fake_limits(address_space_bytes: int, *, cpu_seconds: int = 15) -> None:
        captured["address_space_bytes"] = address_space_bytes
        captured["cpu_seconds"] = cpu_seconds

    monkeypatch.setattr(
        "myntos.core.media_subprocess.apply_media_worker_limits",
        _fake_limits,
    )
    monkeypatch.setattr("sys.argv", ["printout", "invalid_mode"])
    rc = saft_printout._main()
    assert rc == 1
    assert captured["address_space_bytes"] == saft_printout._CHILD_ADDRESS_SPACE
    assert captured["cpu_seconds"] == int(saft_printout._CHILD_TIMEOUT_SECONDS)
    assert captured["cpu_seconds"] == 120


# --- Item 7(a)+(b): KID unseparated year_separator="" collision & sample prefix ------


def test_kid_aar_faktura_unseparated_year_no_collision() -> None:
    """20260001 vs 202660001 (and F-prefixed) produce distinct KIDs under aar_faktura."""
    d = date(2026, 4, 15)
    for doc_a, doc_b, prefix in (
        ("20260001", "202660001", ""),
        ("F20260001", "F202660001", ""),
        ("F20260001", "F202660001", "F"),
    ):
        kid_a_fixed = faktura_kid.build(
            doc_a, issue_date=d, kid_format="aar_faktura", kid_length=10, prefix=prefix
        )
        kid_b_fixed = faktura_kid.build(
            doc_b, issue_date=d, kid_format="aar_faktura", kid_length=10, prefix=prefix
        )
        assert kid_a_fixed != kid_b_fixed
        assert kid_a_fixed.startswith("202600001")
        assert kid_b_fixed.startswith("202660001")
        assert faktura_kid.is_valid(kid_a_fixed)
        assert faktura_kid.is_valid(kid_b_fixed)

        kid_a_var = faktura_kid.build(
            doc_a, issue_date=d, kid_format="aar_faktura", kid_length=None, prefix=prefix
        )
        assert not kid_a_var.startswith("20262026")
        assert kid_a_var.startswith("20261")

    # 5-digit sequential number starting with 2026 (len < 6) is NOT year-stripped.
    short_seq = faktura_kid.build("20261", issue_date=d, kid_format="aar_faktura", kid_length=None)
    assert short_seq.startswith("202620261")


def test_build_sample_document_passes_explicit_prefix_to_kid_preview() -> None:
    """Digit-bearing non-hyphen series prefix must not leak digits into sample PDF KID."""
    acct = CompanyBankAccount(
        account="12345678903",
        is_primary=True,
        ocr_enabled=True,
        ocr_kid_format="dato_faktura",
        ocr_kid_length=None,
        ocr_kid_modulus="mod10",
    )
    company = Company(
        name="Prefix Demo AS",
        orgnr="910000111",
        organisation_form="AS",
        vat_registered=True,
        bank_accounts=[acct],
    )
    issue_day = date(2026, 3, 15)
    sample = faktura_pdf.build_sample_document(
        company,
        issue_date=issue_day,
        document_number="B2B10001",
        prefix="B2B1",
    )
    expected = faktura_kid.build(
        "B2B10001",
        issue_date=issue_day,
        kid_format="dato_faktura",
        kid_length=None,
        prefix="B2B1",
    )
    assert sample.payment_reference == expected
    assert expected.startswith("202603151")


# --- Items 8, 9, 10: Canonical lock ordering & missing FOR UPDATE guards ------------


def test_deadlock_and_sorted_lock_order_invariants() -> None:
    """Guard every Wave 3 AB-BA deadlock fix, sorted lock, and writer lock against regression."""
    # 8.1 leverandor/prepayments.py vs leverandor/service.py
    apply_src = inspect.getsource(leverandor_prepayments.apply_prepayment)
    assert apply_src.index("SupplierInvoice.id") < apply_src.index("SupplierPrepayment.id")
    rev_app_src = inspect.getsource(leverandor_prepayments.reverse_application)
    assert rev_app_src.index("SupplierPrepaymentApplication.id") < rev_app_src.index(
        "_next_voucher_number"
    )
    rev_inv_src = inspect.getsource(leverandor_service.reverse_supplier_invoice)
    assert rev_inv_src.index("SupplierPrepayment.id.asc()") < rev_inv_src.index(
        "SupplierPrepaymentApplication.id.asc()"
    )
    assert rev_inv_src.index("SupplierPrepaymentApplication.id.asc()") < rev_inv_src.index(
        "ledger_service._next_voucher_number("
    )

    # 8.2 lonn/service/posting.py reverse_payroll_run matches post_payroll_run
    rev_pay_src = inspect.getsource(lonn_posting.reverse_payroll_run)
    assert rev_pay_src.index("Company.id") < rev_pay_src.index("PayrollRun.id")
    assert rev_pay_src.index("EmployeeDeduction.id.asc()") < rev_pay_src.index(
        "ledger_service._next_voucher_number("
    )

    # 8.3 reise/service/drafts.py ENK branch locks Company -> TravelClaim ASC
    trip_src = inspect.getsource(reise_drafts.append_kjoring_trip)
    assert trip_src.index("Company.id") < trip_src.index("TravelClaim.id.asc()")
    assert "TravelClaim.id.desc()" not in trip_src

    # 8.4 ztl_service/_payment_reservation.py canonical lock order
    from myntos.integrations.ztl_service import _payment_reservation

    res_pay_src = inspect.getsource(_payment_reservation.reserve_payment_line)
    assert res_pay_src.index("select(PaymentBatch)") < res_pay_src.index("select(SupplierInvoice)")
    assert res_pay_src.index("select(SupplierInvoice)") < res_pay_src.index("select(MvaFiling.id)")
    assert res_pay_src.index("select(MvaFiling.id)") < res_pay_src.index("select(PayrollRun.id)")

    # 9. Sorted multi-row locks in pain001, mottak, avtaler
    from myntos.domain.bank import pain001_guards

    approve_src = inspect.getsource(pain001.approve_payment_batch)
    assert "lock_and_check_approval_conflicts(" in approve_src
    approve_conflicts_src = inspect.getsource(pain001_guards.lock_and_check_approval_conflicts)
    assert "sorted(" in approve_conflicts_src
    assert "dict.fromkeys(" not in approve_conflicts_src

    book_src = inspect.getsource(mottak_service.book_mail_document)
    assert "IncomingMailDocument.id.asc()" in book_src
    assert "sorted({mail_id, *extra_unique_ids})" in book_src

    rent_src = inspect.getsource(avtaler_service.generate_monthly_rent_invoices)
    assert "PropertyLease.id.asc()" in rent_src

    # 10. Fixed-asset post_monthly & lager writers acquire locks before posting
    monthly_src = inspect.getsource(regnskapsmessig.post_monthly)
    assert "FixedAsset.id.asc()" in monthly_src
    assert ".with_for_update()" in monthly_src

    po_src = inspect.getsource(lager_po.receive_purchase_order)
    assert po_src.index("_lock_open_company(db, company)") < po_src.index("PurchaseOrder.id")

    st_src = inspect.getsource(lager_stocktake.reverse_stocktake_voucher)
    assert st_src.index("_lock_open_company(db, company)") < st_src.index("Journal.id")


# --- Item 12: Read-only ZTL progress PDF & stored transaction details ----------------


def test_ztl_read_only_progress_pdf_and_stored_entry_details(client: TestClient) -> None:
    """GET helpers must never mutate DB or call live ZTL."""
    _, cid = _setup_company(client, email="w3-ztl@example.no", orgnr="910000012")

    class _FakeClient:
        async def get_payment_progress_pdf(self, external_id: str) -> tuple[bytes, str]:
            assert external_id == "ext-fx-1"
            return b"%PDF-1.4\n%%EOF\n", "req-new-123"

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        ba = CompanyBankAccount(company_id=cid, account="12345678903", is_primary=True)
        db.add(ba)
        await db.flush()
        consent = BankConsent(
            company_id=cid,
            provider="ztl",
            status="aktiv",
            valid_days=180,
            external_consent_id="cons-1",
        )
        db.add(consent)
        await db.flush()
        conn = BankConnectedAccount(
            company_id=cid,
            consent_id=consent.id,
            company_bank_account_id=ba.id,
            external_account_id="ext-acct-1",
            bban="12345678903",
            currency="NOK",
        )
        db.add(conn)
        await db.flush()
        instr = BankPaymentInstruction(
            company_id=cid,
            consent_id=consent.id,
            connected_account_id=conn.id,
            provider="ztl",
            kind="cross_border",
            external_payment_id="ext-fx-1",
            end_to_end_id="E2E-FX-1",
            source_account="12345678903",
            creditor_name="Berlin Supplier",
            creditor_account="DE89370400440532013000",
            amount=Decimal("100.00"),
            currency="EUR",
            due_date=date(2026, 4, 20),
            status="Completed",
            last_ztl_request_id="req-old-000",
        )
        db.add(instr)
        stmt_file = BankStatementFile(
            company_id=cid,
            filename="ztl.json",
            content_type="application/json",
            byte_size=2,
            sha256="0" * 64,
            storage_key=f"test/w3-ztl-{cid}.json",
            camt_version="ztl-v2",
        )
        db.add(stmt_file)
        await db.flush()
        stmt = BankStatement(
            company_id=cid,
            file_id=stmt_file.id,
            bank_account_id=ba.id,
            statement_ref="S-1",
            from_date=date(2026, 4, 1),
            to_date=date(2026, 4, 30),
            opening_balance=Decimal("0.00"),
            closing_balance=Decimal("500.00"),
        )
        db.add(stmt)
        await db.flush()
        line = BankStatementLine(
            company_id=cid,
            statement_id=stmt.id,
            bank_account_id=ba.id,
            dedup_key="ref:tx-stored-1",
            booking_date=date(2026, 4, 10),
            value_date=date(2026, 4, 10),
            amount=Decimal("500.00"),
            direction=CashFlowDirection.INN,
            currency="NOK",
            counterparty_name="Kunde AS",
            remittance="Faktura 1001",
            kid="1234567897",
            bank_reference="tx-stored-1",
        )
        db.add(line)
        await db.flush()

        # Default persist_request_id=False leaves last_ztl_request_id untouched
        res_ro = await ztl_service.download_payment_progress_pdf(
            db,
            company=company,
            instruction_id=instr.id,
            client=_FakeClient(),  # type: ignore[arg-type]
        )
        assert res_ro.ztl_request_id == "req-new-123"
        assert instr.last_ztl_request_id == "req-old-000"

        # Explicit persist_request_id=True persists it (used by archive_payment_progress_pdf)
        await ztl_service.download_payment_progress_pdf(
            db,
            company=company,
            instruction_id=instr.id,
            persist_request_id=True,
            client=_FakeClient(),  # type: ignore[arg-type]
        )
        assert instr.last_ztl_request_id == "req-new-123"

        # Stored entry details returns line data without calling live ZTL
        details = await ztl_service.get_stored_connected_account_entry_details(
            db,
            company=company,
            connected_account_id=conn.id,
            transaction_id="tx-stored-1",
            storage=None,
        )
        assert details["transaction_id"] == "tx-stored-1"
        assert details["amount"] == "500.00"
        assert details["type"] == "Credit"
        assert details["debtor"] == {"name": "Kunde AS"}
        assert details["remittance_reference"] == "1234567897"

        # Unknown transaction raises 404 OpenBankingNotFoundError
        with pytest.raises(OpenBankingNotFoundError):
            await ztl_service.get_stored_connected_account_entry_details(
                db,
                company=company,
                connected_account_id=conn.id,
                transaction_id="nonexistent-tx",
                storage=None,
            )

    in_app(client, _run)


# --- Item 16: GDPR statutory § 13 actor FKs trigger tombstones -----------------------


def test_erasure_keeps_tombstone_for_statutory_payment_ocr_and_customs_actors(
    client: TestClient,
) -> None:
    """BankPaymentInstruction, OcrImportFile, and CustomsDeclaration actor FKs must stay."""
    uid, cid = _setup_company(client, email="w3-gdpr@example.no", orgnr="910000012")

    async def _check(db: AsyncSession) -> None:
        # Create 4 fresh non-owner users, each referenced only by one statutory actor FK
        users: list[User] = []
        for idx in range(4):
            u = User(email=f"w3-actor-{idx}@example.no", full_name=f"Actor {idx}")
            db.add(u)
            users.append(u)
        await db.flush()

        consent = BankConsent(company_id=cid, provider="ztl", status="aktiv", valid_days=180)
        db.add(consent)
        await db.flush()
        conn = BankConnectedAccount(
            company_id=cid,
            consent_id=consent.id,
            external_account_id="ext-gdpr-1",
            currency="NOK",
        )
        db.add(conn)
        await db.flush()

        instr = BankPaymentInstruction(
            company_id=cid,
            consent_id=consent.id,
            connected_account_id=conn.id,
            provider="ztl",
            kind="domestic",
            end_to_end_id="E2E-GDPR-1",
            source_account="12345678903",
            creditor_name="Lev",
            creditor_account="12345678903",
            amount=Decimal("250.00"),
            currency="NOK",
            due_date=date(2026, 4, 25),
            status="Completed",
            created_by_user_id=users[0].id,
        )
        ocr = OcrImportFile(
            company_id=cid,
            filename="ocr.txt",
            file_format="nets_ocr",
            byte_size=10,
            sha256="1" * 64,
            storage_key=f"test/w3-ocr-{cid}.txt",
            uploaded_by_user_id=users[1].id,
            settled_by_user_id=users[2].id,
        )
        customs = CustomsDeclaration(
            company_id=cid,
            declaration_number="DEC-2026-001",
            declaration_date=date(2026, 4, 1),
            supplier_name="EU Export GmbH",
            customs_value_nok=Decimal("10000.00"),
            mva_code="81",
            vat_amount_nok=Decimal("2500.00"),
            created_by_user_id=users[3].id,
        )
        db.add_all([instr, ocr, customs])
        await db.flush()

        for u in users:
            assert await erasure_checks.is_named_by_records(db, u.id) is True
            await erasure_service.strip_personal_data(db, u)

        await db.flush()
        assert (
            await db.scalar(
                select(BankPaymentInstruction.created_by_user_id).where(
                    BankPaymentInstruction.id == instr.id
                )
            )
            == users[0].id
        )
        assert (
            await db.scalar(
                select(OcrImportFile.uploaded_by_user_id).where(OcrImportFile.id == ocr.id)
            )
            == users[1].id
        )
        assert (
            await db.scalar(
                select(OcrImportFile.settled_by_user_id).where(OcrImportFile.id == ocr.id)
            )
            == users[2].id
        )
        assert (
            await db.scalar(
                select(CustomsDeclaration.created_by_user_id).where(
                    CustomsDeclaration.id == customs.id
                )
            )
            == users[3].id
        )

    assert uid > 0
    in_app(client, _check)


# --- Item 17: HR locked-contract immutability (end_date & avsluttet -> signert) ------


def test_hr_locked_contract_blocks_reopen_and_end_date_mutation_but_allows_termination(
    client: TestClient,
) -> None:
    """Signed/terminated contracts block end_date edits, clear_end_date, and avsluttet->signert."""
    uid, cid = _setup_company(client, email="w3-hr@example.no", orgnr="910000012")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        emp = Employee(
            company_id=company.id,
            employee_number="1",
            full_name="Kari Ansatt",
            fnr_encrypted=b"enc-w3-1",
            fnr_hmac="hmac-w3-1",
            fnr_masked="010190 *****",
        )
        db.add(emp)
        await db.flush()
        contract = await hr_service.create_contract(
            db,
            company=company,
            employee_id=emp.id,
            contract_type=HrContractType.MIDLERTIDIG.value,
            title="Utvikler",
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
            workplace="Oslo",
            weekly_hours=Decimal("37.50"),
            monthly_salary=Decimal("55000.00"),
            probation_months=0,
            status=HrContractStatus.SIGNERT.value,
            user_id=uid,
        )

        # Mutating end_date while staying signert is forbidden
        with pytest.raises(HrContractStateError):
            await hr_service.update_contract(
                db, company=company, contract_id=contract.id, end_date=date(2027, 6, 30)
            )

        # Clearing end_date on a locked contract is forbidden (even when terminating)
        with pytest.raises(HrContractStateError):
            await hr_service.update_contract(
                db,
                company=company,
                contract_id=contract.id,
                clear_end_date=True,
                status=HrContractStatus.AVSLUTTET.value,
            )

        # Transitioning signert -> avsluttet WITH an actual termination end_date is allowed
        terminated = await hr_service.update_contract(
            db,
            company=company,
            contract_id=contract.id,
            end_date=date(2026, 6, 30),
            status=HrContractStatus.AVSLUTTET.value,
        )
        assert terminated.status == HrContractStatus.AVSLUTTET.value
        assert terminated.end_date == date(2026, 6, 30)

        # Reverting avsluttet -> signert is forbidden
        with pytest.raises(HrContractStateError):
            await hr_service.update_contract(
                db,
                company=company,
                contract_id=contract.id,
                status=HrContractStatus.SIGNERT.value,
            )

        # Mutating end_date once avsluttet is forbidden
        with pytest.raises(HrContractStateError):
            await hr_service.update_contract(
                db,
                company=company,
                contract_id=contract.id,
                end_date=date(2026, 9, 30),
            )

    in_app(client, _run)


# --- Item 18: ILIKE wildcard escaping across all 6 missed domain services ------------


def test_ilike_wildcard_escaping_across_six_domain_services(client: TestClient) -> None:
    """Literal '%' and '_' in search filters must not act as SQL ILIKE wildcards."""
    _, cid = _setup_company(client, email="w3-like@example.no", orgnr="910000012")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None

        # Parties (ledger/parties.py)
        p_match = await party_service.create_party(
            db, company=company, party_type=PartyType.KUNDE, name="Rabatt 25% Kunde AS"
        )
        p_other = await party_service.create_party(
            db, company=company, party_type=PartyType.KUNDE, name="Rabatt 2500 Kunde AS"
        )
        found_parties = await party_service.list_parties(db, company=company, search="25%")
        assert [p.id for p in found_parties] == [p_match.id]

        # CRM contacts & deals (crm/service.py)
        c_match = await crm_service.create_contact(
            db, company=company, party_id=p_match.id, full_name="Ola_Nordmann"
        )
        await crm_service.create_contact(
            db, company=company, party_id=p_match.id, full_name="OlaXNordmann"
        )
        found_contacts = await crm_service.list_contacts(db, company=company, search="Ola_")
        assert [c.id for c in found_contacts] == [c_match.id]

        d_match = await crm_service.create_deal(
            db, company=company, party_id=p_match.id, title="Avtale 25% rabatt"
        )
        await crm_service.create_deal(
            db, company=company, party_id=p_match.id, title="Avtale 2500 kr"
        )
        found_deals = await crm_service.list_deals(db, company=company, search="25%")
        assert [d.id for d in found_deals] == [d_match.id]

        # Products (produkter/service.py)
        prod_match = await produkter_service.create_product(
            db, company=company, name="Konsulent 25% mva", unit_price=Decimal("1000.00")
        )
        await produkter_service.create_product(
            db, company=company, name="Konsulent 250 timer", unit_price=Decimal("1000.00")
        )
        found_prods = await produkter_service.list_products(db, company=company, search="25%")
        assert [p.id for p in found_prods] == [prod_match.id]

        # Quotes (tilbud/service.py): use p_other so buyer_name does not contain "25%"
        q_match = await tilbud_service.create_quote(
            db,
            company=company,
            party_id=p_other.id,
            issue_date=date(2026, 4, 1),
            intro_text="Tilbud med 25% mva",
            lines=[
                tilbud_service.QuoteLineInput(
                    description="Tjeneste",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1000.00"),
                    tax_code="3",
                )
            ],
        )
        await tilbud_service.create_quote(
            db,
            company=company,
            party_id=p_other.id,
            issue_date=date(2026, 4, 1),
            intro_text="Tilbud med 2500 kr",
            lines=[
                tilbud_service.QuoteLineInput(
                    description="Tjeneste",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1000.00"),
                    tax_code="3",
                )
            ],
        )
        found_quotes = await tilbud_service.list_quotes(db, company=company, search="25%")
        assert [q.id for q in found_quotes] == [q_match.id]

        # Ledger cash-flow views & bilagsjournal vouchers (ledger/service/views.py & vouchers.py)
        tx_match = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="salg_hoy_sats",
            occurred_on=date(2026, 4, 5),
            gross_amount=Decimal("1250.00"),
            description="Salg med 25% mva",
        )
        await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="salg_hoy_sats",
            occurred_on=date(2026, 4, 5),
            gross_amount=Decimal("1250.00"),
            description="Salg med 2500 stk",
        )
        cf_rows = await ledger_service.list_cash_flows(db, company=company, search="25%")
        assert [r.id for r in cf_rows] == [tx_match.id]

        v_page = await vouchers_service.list_vouchers(db, company=company, year=2026, search="25%")
        assert [v.id for v in v_page.vouchers] == [tx_match.id]

    in_app(client, _run)


# --- Item 21: Rule 13 residual ZTL coupling eliminated -------------------------------


def test_open_banking_rule13_decoupling() -> None:
    """Generic open_banking & operator stats must not hardcode a provider name or import ztl."""
    aritma = open_banking.get_provider("aritma")
    assert "ZTL" not in aritma.configuration_hint()
    assert open_banking.default_provider_code() in open_banking.registered_provider_codes()
    assert open_banking.resolve_environment() in {"sandbox", "production"}
    assert isinstance(open_banking.any_provider_configured(), bool)
    assert isinstance(open_banking.any_webhook_configured(), bool)

    ob_src = inspect.getsource(open_banking)
    assert "ztl_service._consent_health" not in ob_src

    stats_src = inspect.getsource(operator_stats)
    assert "from myntos.integrations import open_banking, ztl" not in stats_src
    assert "ztl.resolve_" not in stats_src
