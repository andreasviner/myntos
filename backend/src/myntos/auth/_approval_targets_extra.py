"""Extended target descriptions for approval cards (path-scoped & JSON-body targets).

Split out of :mod:`myntos.auth.approval_targets` to keep both modules concise
while giving every mutating or outbound route a clear, accurate Norwegian
description read strictly from the company's own database rows.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.avtaler.models import (
    CompanyContract,
    ControlChecklist,
    ControlChecklistItem,
    PropertyLease,
)
from myntos.domain.bank.payment_models import OcrImportFile, PaymentBatch
from myntos.domain.byraa.models import (
    AmlKycCheck,
    ClientChecklist,
    ClientChecklistItem,
    EngagementLetter,
    VoucherComment,
)
from myntos.domain.crm.models import CrmActivity, CrmDeal, PartyContact
from myntos.domain.dokumentarkiv import service as dokumentarkiv_service
from myntos.domain.faktura.models import InvoiceReminder, ReminderKind
from myntos.domain.faktura.portal_models import (
    CustomerGroup,
    DocumentShareLink,
    InvoiceExtraAttachment,
)
from myntos.domain.firmakort.models import CardTransaction, CorporateCard
from myntos.domain.forening.models import AssociationMember, DonorGift
from myntos.domain.fravaer.models import AbsenceRecord
from myntos.domain.hr.models import (
    HrCertificate,
    HrChecklistItem,
    HrContract,
    HrEquipment,
)
from myntos.domain.klima.models import ClimateActivityOverride
from myntos.domain.konsern.models import (
    CompanyGroup,
    CompanyGroupMember,
    IntercompanyElimination,
)
from myntos.domain.lager.models import PurchaseOrder, Warehouse
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.lonn.models import (
    CustomPayCode,
    Employee,
    EmployeeBenefit,
    EmployeeDeduction,
    PayrollRun,
    PayrollRunLine,
)
from myntos.domain.mottak.autopost_models import SupplierCodingRule
from myntos.domain.peppol.models import PeppolTransmission
from myntos.domain.skatt_ekstra.models import CustomsDeclaration
from myntos.domain.timer.models import TimeActivityPreset, TimesheetPeriod
from myntos.domain.vaktplan.models import ResourceAllocation, ShiftSwapRequest, WorkShift
from myntos.skattemelding.models import SkattemeldingAttachment

Describe = Callable[[AsyncSession, Company, str, int], Awaitable[str]]


class TargetRecordMissingError(LookupError):
    """Raised when a company-scoped target row does not exist in the books."""


def _dato(value: date) -> str:
    return value.strftime("%d.%m.%Y")


async def _emp_name(db: AsyncSession, company: Company, employee_id: int | None) -> str:
    if employee_id is None:
        return "ukjent ansatt"
    name = await db.scalar(
        select(Employee.full_name).where(
            Employee.id == employee_id,
            Employee.company_id == company.id,
        )
    )
    return name or f"ansatt #{employee_id}"


async def describe_archive_document(db: AsyncSession, company: Company, pk: int) -> str:
    """Describe a ``CompanyDocument`` in ``/dokumentarkiv/{document_id}``."""
    doc = await dokumentarkiv_service.get_document(db, company=company, document_id=pk)
    if doc.title and doc.title != doc.filename:
        return f"Dokumentet «{doc.title}» ({doc.filename}) i dokumentarkivet"
    return f"Dokumentet «{doc.filename}» i dokumentarkivet"


async def describe_invoice_extra_attachment(db: AsyncSession, company: Company, pk: int) -> str:
    row = await db.scalar(
        select(InvoiceExtraAttachment).where(
            InvoiceExtraAttachment.id == pk,
            InvoiceExtraAttachment.company_id == company.id,
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke fakturavedlegget")
    return f"Fakturavedlegget «{row.filename}»"


async def describe_skattemelding_attachment(db: AsyncSession, company: Company, pk: int) -> str:
    row = await db.scalar(
        select(SkattemeldingAttachment).where(
            SkattemeldingAttachment.id == pk,
            SkattemeldingAttachment.company_id == company.id,
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke skattemeldingsvedlegget")
    return f"Vedlegget «{row.filename}» til skattemeldingen for {row.year}"


async def describe_autopost_rule(db: AsyncSession, company: Company, pk: int) -> str:
    row = await db.scalar(
        select(SupplierCodingRule).where(
            SupplierCodingRule.id == pk,
            SupplierCodingRule.company_id == company.id,
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke konteringsregelen")
    target = row.supplier_name_contains or row.supplier_orgnr or row.line_keyword or f"regel #{pk}"
    return f"Konteringsregelen for {target} (konto {row.account_number})"


async def _timesheet_period(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(TimesheetPeriod).where(
            TimesheetPeriod.id == pk,
            TimesheetPeriod.company_id == company.id,
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke timelisteperioden")
    who = await _emp_name(db, company, row.employee_id)
    return (
        f"Timelisteperioden {_dato(row.period_start)} til {_dato(row.period_end)} "
        f"for {who} (status {row.status})"
    )


async def _absence(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(AbsenceRecord)
        .options(selectinload(AbsenceRecord.employee))
        .where(AbsenceRecord.id == pk, AbsenceRecord.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke fraværsregistreringen")
    who = row.employee.full_name if row.employee else f"ansatt #{row.employee_id}"
    return (
        f"Fraværet ({row.kind}) for {who}, {_dato(row.start_date)} til {_dato(row.end_date)} "
        f"({row.workdays} virkedager)"
    )


async def own_absence(
    db: AsyncSession, company: Company, path: str, pk: int, *, user_id: int | None
) -> str:
    """Describe an absence only when it belongs to ``user_id`` (ansattportal ownership)."""
    if user_id is None or "/ansatt/fravaer/" not in path:
        raise TargetRecordMissingError("finner ikke fraværsregistreringen")
    own_emp_id = await db.scalar(
        select(Employee.id).where(Employee.company_id == company.id, Employee.user_id == user_id)
    )
    row = await db.scalar(
        select(AbsenceRecord)
        .options(selectinload(AbsenceRecord.employee))
        .where(AbsenceRecord.id == pk, AbsenceRecord.company_id == company.id)
    )
    if row is None or own_emp_id is None or row.employee_id != own_emp_id:
        raise TargetRecordMissingError("finner ikke fraværsregistreringen")
    who = row.employee.full_name if row.employee else f"ansatt #{row.employee_id}"
    return (
        f"Fraværet ({row.kind}) for {who}, {_dato(row.start_date)} til {_dato(row.end_date)} "
        f"({row.workdays} virkedager)"
    )


async def _corporate_card(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(CorporateCard).where(CorporateCard.id == pk, CorporateCard.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke firmakortet")
    digits = f" (**** {row.last_four})" if row.last_four else ""
    return f"Firmakortet «{row.card_name}»{digits} ({row.holder_name})"


async def _card_transaction(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(CardTransaction).where(
            CardTransaction.id == pk, CardTransaction.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke korttransaksjonen")
    label = row.merchant or row.description or "uten tekst"
    return f"Korttransaksjonen {_dato(row.tx_date)}: {label}, {_kroner(row.amount)} {row.currency}"


async def _customs_declaration(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(CustomsDeclaration).where(
            CustomsDeclaration.id == pk, CustomsDeclaration.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke tolldeklarasjonen")
    supplier = f" fra {row.supplier_name}" if row.supplier_name else ""
    return (
        f"Tolldeklarasjonen {row.declaration_number}{supplier} "
        f"({_dato(row.declaration_date)}, mva {_kroner(row.vat_amount_nok)} kr)"
    )


async def _ocr_file(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(OcrImportFile).where(OcrImportFile.id == pk, OcrImportFile.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke OCR-filen")
    return (
        f"OCR-filen «{row.filename}» ({row.total_count} innbetalinger, "
        f"{_kroner(row.total_amount)} kr)"
    )


async def _payment_batch(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(PaymentBatch).where(PaymentBatch.id == pk, PaymentBatch.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke betalingsbunken")
    return (
        f"Betalingsbunken {row.batch_reference} ({row.item_count} betalinger, "
        f"{_kroner(row.total_amount)} {row.currency})"
    )


async def _purchase_order(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(PurchaseOrder).where(PurchaseOrder.id == pk, PurchaseOrder.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke innkjøpsordren")
    return f"Innkjøpsordren {row.po_number} ({_dato(row.order_date)}, status {row.status})"


async def _warehouse(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(Warehouse).where(Warehouse.id == pk, Warehouse.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke lageret")
    return f"Lageret {row.code} «{row.name}»"


async def _peppol_transmission(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(PeppolTransmission).where(
            PeppolTransmission.id == pk,
            PeppolTransmission.company_id == company.id,
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke EHF-sendingen")
    return f"EHF-sendingen til {row.recipient} (status {row.status.value})"


async def _company_bank_account(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(CompanyBankAccount).where(
            CompanyBankAccount.id == pk, CompanyBankAccount.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke bankkontoen")
    label = f" ({row.label})" if row.label else ""
    return f"Bankkontoen {row.account}{label}"


async def _employee_benefit(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(EmployeeBenefit).where(
            EmployeeBenefit.id == pk, EmployeeBenefit.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke naturalytelsen")
    return f"Naturalytelsen «{row.description}» ({_kroner(row.monthly_taxable_value)} kr/mnd)"


async def _employee_deduction(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(EmployeeDeduction).where(
            EmployeeDeduction.id == pk, EmployeeDeduction.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke lønnstrekket")
    who = await _emp_name(db, company, row.employee_id)
    creditor = f" til {row.creditor_name}" if row.creditor_name else ""
    return f"Lønnstrekket ({row.deduction_kind}) for {who}{creditor}"


async def _pay_code(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(CustomPayCode).where(CustomPayCode.id == pk, CustomPayCode.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke lønnsarten")
    return f"Lønnsarten {row.code} «{row.name}» (konto {row.gl_account})"


async def _property_lease(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(PropertyLease).where(PropertyLease.id == pk, PropertyLease.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke leieavtalen")
    unit = f" ({row.unit_label})" if row.unit_label else ""
    return f"Leieavtalen «{row.property_name}»{unit} ({_kroner(row.monthly_rent_nok)} kr/mnd)"


async def _contract(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    if "/hr/kontrakter/" in path:
        hr_row = await db.scalar(
            select(HrContract).where(HrContract.id == pk, HrContract.company_id == company.id)
        )
        if hr_row is None:
            raise TargetRecordMissingError("finner ikke arbeidsavtalen")
        who = await _emp_name(db, company, hr_row.employee_id)
        return f"Arbeidsavtalen «{hr_row.title}» for {who}"
    row = await db.scalar(
        select(CompanyContract).where(
            CompanyContract.id == pk, CompanyContract.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke avtalen")
    counterparty = f" med {row.counterparty_name}" if row.counterparty_name else ""
    return f"Avtalen «{row.title}»{counterparty}"


async def _checklist(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    if "/byraa/sjekklister/" in path:
        b_row = await db.scalar(
            select(ClientChecklist).where(
                ClientChecklist.id == pk, ClientChecklist.company_id == company.id
            )
        )
        if b_row is None:
            raise TargetRecordMissingError("finner ikke byråsjekklisten")
        return f"Byråsjekklisten «{b_row.title}» ({b_row.period_label})"
    row = await db.scalar(
        select(ControlChecklist).where(
            ControlChecklist.id == pk, ControlChecklist.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke kontrollsjekklisten")
    return f"Kontrollsjekklisten «{row.title}»"


async def _checklist_item(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    if "/byraa/sjekklister/" in path:
        b_item = await db.scalar(
            select(ClientChecklistItem).where(
                ClientChecklistItem.id == pk, ClientChecklistItem.company_id == company.id
            )
        )
        if b_item is None:
            raise TargetRecordMissingError("finner ikke sjekklistepunktet")
        return f"Sjekklistepunktet «{b_item.title}»"
    if "/hr/sjekkliste/" in path:
        hr_item = await db.scalar(
            select(HrChecklistItem).where(
                HrChecklistItem.id == pk, HrChecklistItem.company_id == company.id
            )
        )
        if hr_item is None:
            raise TargetRecordMissingError("finner ikke HR-sjekklistepunktet")
        return f"HR-sjekklistepunktet «{hr_item.title}» ({hr_item.phase})"
    c_item = await db.scalar(
        select(ControlChecklistItem).where(
            ControlChecklistItem.id == pk, ControlChecklistItem.company_id == company.id
        )
    )
    if c_item is None:
        raise TargetRecordMissingError("finner ikke sjekklistepunktet")
    return f"Kontrollpunktet «{c_item.prompt}»"


async def _group(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    if "/utsendelse/kundegrupper/" in path:
        cg = await db.scalar(
            select(CustomerGroup).where(
                CustomerGroup.id == pk, CustomerGroup.company_id == company.id
            )
        )
        if cg is None:
            raise TargetRecordMissingError("finner ikke kundegruppen")
        return f"Kundegruppen «{cg.name}»"
    kg = await db.scalar(
        select(CompanyGroup).where(CompanyGroup.id == pk, CompanyGroup.company_id == company.id)
    )
    if kg is None:
        raise TargetRecordMissingError("finner ikke konserngruppen")
    return f"Konserngruppen «{kg.name}»"


async def _member(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    if "/forening/medlemmer/" in path:
        m = await db.scalar(
            select(AssociationMember).where(
                AssociationMember.id == pk, AssociationMember.company_id == company.id
            )
        )
        if m is None:
            raise TargetRecordMissingError("finner ikke foreningsmedlemmet")
        return f"Medlemmet {m.full_name} ({m.tier_name}, {_kroner(m.annual_dues_nok)} kr/år)"
    gm = await db.scalar(
        select(CompanyGroupMember).where(
            CompanyGroupMember.id == pk, CompanyGroupMember.company_id == company.id
        )
    )
    if gm is None:
        raise TargetRecordMissingError("finner ikke konsernmedlemmet")
    return f"Konsernmedlemmet ({gm.role}, {gm.ownership_percent} %)"


async def _gift(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(DonorGift).where(DonorGift.id == pk, DonorGift.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke gaven")
    return f"Gaven fra {row.donor_name} ({_dato(row.gift_date)}, {_kroner(row.amount_nok)} kr)"


async def _contact(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(PartyContact).where(PartyContact.id == pk, PartyContact.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke kontaktpersonen")
    role = f" ({row.role_title})" if row.role_title else ""
    return f"Kontaktpersonen {row.full_name}{role}"


async def _deal(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(select(CrmDeal).where(CrmDeal.id == pk, CrmDeal.company_id == company.id))
    if row is None:
        raise TargetRecordMissingError("finner ikke salgsmuligheten")
    return f"Salgsmuligheten «{row.title}» ({_kroner(row.value_nok)} kr, fase {row.stage})"


async def _activity(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(CrmActivity).where(CrmActivity.id == pk, CrmActivity.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke CRM-aktiviteten")
    return f"CRM-aktiviteten «{row.subject}» ({row.activity_kind})"


async def _certificate(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(HrCertificate).where(HrCertificate.id == pk, HrCertificate.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke sertifikatet")
    who = await _emp_name(db, company, row.employee_id)
    return f"Sertifikatet «{row.name}» for {who}"


async def _equipment(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(HrEquipment).where(HrEquipment.id == pk, HrEquipment.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke utstyret")
    who = await _emp_name(db, company, row.employee_id)
    return f"Utstyret «{row.item_name}» hos {who}"


async def _aml_check(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(AmlKycCheck).where(AmlKycCheck.id == pk, AmlKycCheck.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke hvitvaskingskontrollen")
    return f"Hvitvaskingskontrollen (risikonivå: {row.risk_level})"


async def _engagement_letter(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(EngagementLetter).where(
            EngagementLetter.id == pk, EngagementLetter.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke oppdragsavtalen")
    return f"Oppdragsavtalen med {row.firm_name} (status {row.status})"


async def _voucher_comment(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(VoucherComment).where(
            VoucherComment.id == pk, VoucherComment.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke bilagskommentaren")
    return f"Bilagskommentaren på bilag #{row.transaction_pk}"


async def _work_shift(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(WorkShift).where(WorkShift.id == pk, WorkShift.company_id == company.id)
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke vakten")
    return (
        f"Vakten {_dato(row.shift_date)} ({row.start_time}-{row.end_time}, "
        f"{row.planned_hours} timer)"
    )


async def own_shift(
    db: AsyncSession, company: Company, path: str, pk: int, *, user_id: int | None
) -> str:
    """Describe a shift only when it belongs to ``user_id`` or is an open shift being claimed."""
    if user_id is None or "/ansatt/vakter/" not in path:
        raise TargetRecordMissingError("finner ikke vakten")
    own_emp_id = await db.scalar(
        select(Employee.id).where(Employee.company_id == company.id, Employee.user_id == user_id)
    )
    row = await db.scalar(
        select(WorkShift).where(WorkShift.id == pk, WorkShift.company_id == company.id)
    )
    is_claiming_open = (
        path.rstrip("/").endswith("/ta") and row is not None and row.employee_id is None
    )
    if (
        row is None
        or own_emp_id is None
        or (row.employee_id != own_emp_id and not is_claiming_open)
    ):
        raise TargetRecordMissingError("finner ikke vakten")
    return (
        f"Vakten {_dato(row.shift_date)} ({row.start_time}-{row.end_time}, "
        f"{row.planned_hours} timer)"
    )


async def _shift_swap(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(ShiftSwapRequest).where(
            ShiftSwapRequest.id == pk, ShiftSwapRequest.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke vaktbytteforespørselen")
    return f"Vaktbytteforespørselen for vakt #{row.shift_id} (status {row.status})"


async def _allocation(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(ResourceAllocation).where(
            ResourceAllocation.id == pk, ResourceAllocation.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke ressursallokeringen")
    who = await _emp_name(db, company, row.employee_id)
    return (
        f"Ressursallokeringen for {who} fra uke {_dato(row.week_start)} "
        f"({row.allocated_hours} timer)"
    )


async def _elimination(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(IntercompanyElimination).where(
            IntercompanyElimination.id == pk, IntercompanyElimination.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke konsernelimineringen")
    amount = row.debit if row.debit > Decimal("0") else row.credit
    return (
        f"Konsernelimineringen «{row.description}» ({row.financial_year}, "
        f"konto {row.account_number}, {_kroner(amount)} kr)"
    )


async def _climate_override(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(ClimateActivityOverride).where(
            ClimateActivityOverride.id == pk, ClimateActivityOverride.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke klimaregistreringen")
    return f"Klimaregistreringen «{row.description}» ({row.financial_year}, {row.co2e_kg} kg CO2e)"


async def _share_link(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(DocumentShareLink).where(
            DocumentShareLink.id == pk, DocumentShareLink.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke delingslenken")
    kind = "faktura" if row.document_kind.value == "faktura" else "tilbud"
    return f"Delingslenken for {kind}"


async def _activity_preset(db: AsyncSession, company: Company, _path: str, pk: int) -> str:
    row = await db.scalar(
        select(TimeActivityPreset).where(
            TimeActivityPreset.id == pk, TimeActivityPreset.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke aktivitetsmalen")
    return f"Aktivitetsmalen «{row.name}»"


async def _year_label(_db: AsyncSession, _company: Company, path: str, pk: int) -> str:
    if "/budsjett/" in path:
        return f"Budsjettet for {pk}"
    if "/skattemelding/" in path:
        return f"Skattemeldingen for {pk}"
    return f"Regnskapsåret {pk}"


async def describe_payslip_line(db: AsyncSession, company: Company, pk: int) -> str:
    """Describe a ``PayrollRunLine`` referenced by ``/utsendelse/epost/send``."""
    row = await db.scalar(
        select(PayrollRunLine).where(
            PayrollRunLine.id == pk, PayrollRunLine.company_id == company.id
        )
    )
    if row is None:
        raise TargetRecordMissingError("finner ikke lønnsslippen")
    period = await db.scalar(
        select(PayrollRun.period).where(
            PayrollRun.id == row.payroll_run_id, PayrollRun.company_id == company.id
        )
    )
    period_label = f" for {period}" if period else ""
    return f"Lønnsslipp{period_label} til {row.employee_name}, netto {_kroner(row.net_pay)} kr"


async def describe_reminder_with_invoice(db: AsyncSession, company: Company, pk: int) -> str:
    """Describe an ``InvoiceReminder`` together with its invoice number and buyer name."""
    from myntos.domain.faktura.errors import ReminderNotFoundError
    from myntos.domain.faktura.models import SalesDocument

    reminder = await db.scalar(
        select(InvoiceReminder).where(
            InvoiceReminder.id == pk, InvoiceReminder.company_id == company.id
        )
    )
    if reminder is None:
        raise ReminderNotFoundError("finner ikke purringen")
    names = {
        ReminderKind.BETALINGSPAMINNELSE: "Betalingspåminnelse",
        ReminderKind.PURRING: "Purring",
        ReminderKind.INKASSOVARSEL: "Inkassovarsel",
    }
    doc = await db.scalar(
        select(SalesDocument).where(
            SalesDocument.id == reminder.sales_document_id,
            SalesDocument.company_id == company.id,
        )
    )
    doc_suffix = ""
    if doc is not None:
        num = f" nr. {doc.document_number}" if doc.document_number else ""
        doc_suffix = f" på faktura{num} til {doc.buyer_name}"
    return (
        f"{names[reminder.kind]} nr. {reminder.sequence_no}{doc_suffix} "
        f"({_dato(reminder.sent_date)}, {_kroner(reminder.total_amount)} kr)"
    )


async def describe_body_targets(
    db: AsyncSession,
    company: Company,
    path: str,
    body: bytes | None,
    *,
    describe_sales_document: Describe,
    describe_quote: Describe,
    is_handled_error: Callable[[Exception], bool],
) -> list[str]:
    """Describe target record(s) named in a JSON request body (e.g. ``/utsendelse/epost/send``)."""
    if not body:
        return []
    try:
        parsed: Any = json.loads(body)
    except ValueError:
        return []
    if not isinstance(parsed, dict):
        return []

    normalized = path.rstrip("/")
    if normalized.endswith("/utsendelse/epost/send"):
        kind = str(parsed.get("document_kind") or "").strip().lower()
        ref_id = parsed.get("document_ref_id")
        recipient = str(parsed.get("recipient_email") or "").strip()
        if not isinstance(ref_id, int) or isinstance(ref_id, bool) or ref_id <= 0:
            return []
        gone_names = {
            "faktura": "Fakturaen",
            "tilbud": "Tilbudet",
            "purring": "Purringen",
            "lonnsslipp": "Lønnsslippen",
        }
        try:
            if kind == "faktura":
                desc = await describe_sales_document(db, company, "/faktura/", ref_id)
            elif kind == "tilbud":
                desc = await describe_quote(db, company, "/tilbud/", ref_id)
            elif kind == "purring":
                desc = await describe_reminder_with_invoice(db, company, ref_id)
            elif kind == "lonnsslipp":
                desc = await describe_payslip_line(db, company, ref_id)
            else:
                return []
        except Exception as exc:
            if not (isinstance(exc, TargetRecordMissingError) or is_handled_error(exc)):
                raise
            gone = gone_names.get(kind, "Dokumentet")
            return [f"{gone} finnes ikke i regnskapet"]
        if recipient:
            return [f"{desc} (sendes til {recipient})"]
        return [desc]

    if normalized.endswith("/utsendelse/purreplan/kjor"):
        doc_ids = parsed.get("document_ids")
        if isinstance(doc_ids, list) and doc_ids:
            lines: list[str] = []
            for raw_id in doc_ids[:10]:
                if isinstance(raw_id, int) and not isinstance(raw_id, bool) and raw_id > 0:
                    try:
                        lines.append(
                            await describe_sales_document(db, company, "/faktura/", raw_id)
                        )
                    except Exception as exc:
                        if not is_handled_error(exc):
                            raise
                        lines.append("Fakturaen finnes ikke i regnskapet")
            if len(doc_ids) > 10:
                lines.append(f"og {len(doc_ids) - 10} flere fakturaer")
            return lines
        return []

    if normalized.endswith(("/mva/termin/send", "/mva/termin/kontroll")):
        aar = parsed.get("aar")
        termin = parsed.get("termin")
        naering = parsed.get("naering")
        if isinstance(aar, int) and not isinstance(aar, bool):
            cat = " (primærnæring)" if naering == "primaernaering" else ""
            if isinstance(termin, int) and not isinstance(termin, bool):
                return [f"MVA-meldingen for termin {termin} i {aar}{cat}"]
            return [f"MVA-meldingen for {aar}{cat}"]
        return []

    if normalized.endswith("/amelding/send"):
        year = parsed.get("year")
        month = parsed.get("month")
        if isinstance(year, int) and isinstance(month, int):
            return [f"A-meldingen for {year}-{month:02d}"]
        return []

    if normalized.endswith(("/aarsregnskap/send", "/aarsregnskap/klargjor")):
        aar = parsed.get("aar")
        if isinstance(aar, int) and not isinstance(aar, bool):
            return [f"Årsregnskapet for {aar}"]
        return []

    if normalized.endswith("/skattemelding/kontroll"):
        aar = parsed.get("aar")
        if isinstance(aar, int) and not isinstance(aar, bool):
            return [f"Skattemeldingen for {aar}"]
        return []

    if normalized.endswith("/aksjonaer/send"):
        aar = parsed.get("aar")
        if isinstance(aar, int) and not isinstance(aar, bool):
            return [f"Aksjonærregisteroppgaven for {aar}"]
        return []

    return []


_SCHEDULE_KIND_LABELS: dict[str, str] = {
    "konsernbidrag": "konsernbidrag",
    "fritaksmetoden": "fritaksmetoden",
    "rentebegrensning": "rentebegrensning",
    "gevinst_tap": "gevinst- og tapskonto",
}


def describe_non_numeric_param(name: str, raw: str, path: str) -> str | None:
    """Human-readable Norwegian label for known non-numeric path parameters."""
    cleaned = raw.strip()
    if not cleaned:
        return None
    if name == "schedule_kind":
        label = _SCHEDULE_KIND_LABELS.get(cleaned.lower(), cleaned)
        return f"Skatteberegningen ({label})"
    if name == "job_id" and "/skattemelding/" in path:
        return f"Valideringsjobben for skattemeldingen ({cleaned})"
    return None


def gone_label_for(name: str, path: str, fallbacks: dict[str, str], named: dict[str, str]) -> str:
    """Path-aware Norwegian subject noun when a target record no longer exists."""
    if name == "document_id" and "/dokumentarkiv/" in path:
        return "Dokumentet i dokumentarkivet"
    if name == "attachment_id" and "/utsendelse/faktura/" in path:
        return "Fakturavedlegget"
    if name == "attachment_id" and "/skattemelding/" in path:
        return "Skattemeldingsvedlegget"
    if name == "rule_id" and "/autopost/" in path:
        return "Konteringsregelen"
    if name == "claim_id" and "/lonn/nav-refusjon/" in path:
        return "NAV-refusjonskravet"
    if name == "event_id" and "/anlegg/" in path:
        return "Anleggshendelsen"
    if name == "event_id" and "/koblinger/" in path:
        return "Det synkroniserte oppgjøret"
    if name == "event_id" and "/verdipapirer/" in path:
        return "Verdipapirhendelsen"
    if name == "connection_id":
        return "Tilkoblingen"
    if name == "contract_id" and "/hr/kontrakter/" in path:
        return "Arbeidsavtalen"
    if name == "checklist_id" and "/byraa/sjekklister/" in path:
        return "Byråsjekklisten"
    if name == "item_id" and "/hr/sjekkliste/" in path:
        return "HR-sjekklistepunktet"
    if name == "group_id" and "/utsendelse/kundegrupper/" in path:
        return "Kundegruppen"
    if name == "member_id" and "/forening/medlemmer/" in path:
        return "Foreningsmedlemmet"
    return fallbacks.get(name, named.get(name, name))


EXTRA_DESCRIBE: dict[str, Describe] = {
    "aar": _year_label,
    "year": _year_label,
    "period_id": _timesheet_period,
    "absence_id": _absence,
    "card_id": _corporate_card,
    "tx_id": _card_transaction,
    "declaration_id": _customs_declaration,
    "ocr_file_id": _ocr_file,
    "batch_id": _payment_batch,
    "po_id": _purchase_order,
    "warehouse_id": _warehouse,
    "bank_account_id": _company_bank_account,
    "benefit_id": _employee_benefit,
    "deduction_id": _employee_deduction,
    "pay_code_id": _pay_code,
    "lease_id": _property_lease,
    "contract_id": _contract,
    "checklist_id": _checklist,
    "item_id": _checklist_item,
    "group_id": _group,
    "member_id": _member,
    "gift_id": _gift,
    "contact_id": _contact,
    "deal_id": _deal,
    "activity_id": _activity,
    "certificate_id": _certificate,
    "equipment_id": _equipment,
    "check_id": _aml_check,
    "letter_id": _engagement_letter,
    "comment_id": _voucher_comment,
    "shift_id": _work_shift,
    "swap_id": _shift_swap,
    "allocation_id": _allocation,
    "elimination_id": _elimination,
    "override_id": _climate_override,
    "link_id": _share_link,
    "preset_id": _activity_preset,
    "transmission_id": _peppol_transmission,
}

EXTRA_NAMED: dict[str, str] = {
    "adjustment_id": "Mva-justeringen",
    "reclassification_id": "Mva-omklassifiseringen",
    "retroactive_id": "Det tilbakegående mva-oppgjøret",
    "transfer_id": "Terminflyttingen",
    "transaction_pk": "Bilaget",
    "party_id": "Kunden eller leverandøren",
    "period_id": "Timelisteperioden",
    "absence_id": "Fraværet",
    "card_id": "Firmakortet",
    "tx_id": "Korttransaksjonen",
    "declaration_id": "Tolldeklarasjonen",
    "ocr_file_id": "OCR-filen",
    "batch_id": "Betalingsbunken",
    "po_id": "Innkjøpsordren",
    "warehouse_id": "Lageret",
    "bank_account_id": "Bankkontoen",
    "benefit_id": "Naturalytelsen",
    "deduction_id": "Lønnstrekket",
    "pay_code_id": "Lønnsarten",
    "lease_id": "Leieavtalen",
    "contract_id": "Avtalen",
    "checklist_id": "Sjekklisten",
    "item_id": "Sjekklistepunktet",
    "group_id": "Konserngruppen",
    "member_id": "Konsernmedlemmet",
    "gift_id": "Gaven",
    "contact_id": "Kontaktpersonen",
    "deal_id": "Salgsmuligheten",
    "activity_id": "CRM-aktiviteten",
    "certificate_id": "Sertifikatet",
    "equipment_id": "Utstyret",
    "check_id": "Hvitvaskingskontrollen",
    "letter_id": "Oppdragsavtalen",
    "comment_id": "Bilagskommentaren",
    "shift_id": "Vakten",
    "swap_id": "Vaktbytteforespørselen",
    "allocation_id": "Ressursallokeringen",
    "elimination_id": "Konsernelimineringen",
    "override_id": "Klimaregistreringen",
    "link_id": "Delingslenken",
    "preset_id": "Aktivitetsmalen",
    "transmission_id": "EHF-sendingen",
    "job_id": "Valideringsjobben",
    "schedule_kind": "Skatteberegningen",
    "aar": "Regnskapsåret",
    "year": "Regnskapsåret",
}

EXTRA_GONE: dict[str, str] = {**EXTRA_NAMED}
