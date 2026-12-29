"""Business logic for associations & nonprofits (lag og forening).

Covers:
- Member register CRUD (strictly company-scoped).
- One-click batch annual dues (``kontingent``) draft invoice generator: creates
  a customer :class:`~myntos.domain.ledger.models.Party` if needed and generates
  exempt (VAT code ``"6"`` when VAT-registered per mval. § 3-13, else ``"0"``)
  draft :class:`~myntos.domain.faktura.models.SalesDocument` invoices.
- Donor gift register with automatic national-ID masking (never stores plaintext
  11-digit fnr!) and annual **Gaveinnberetning** summary applying Norwegian 2026
  500 kr minimum and 25 000 kr maximum deduction limits (skatteloven § 6-50).
- Simplified-model **momskompensasjon** calculator (Lotteri- og stiftelsestilsynet,
  forskrift om merverdiavgiftskompensasjon for frivillige organisasjoner § 8):
  100 000 kr minimum operating cost threshold, 8 % up to 7 000 000 kr, 6 % above.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Final

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.service import LineInput
from myntos.domain.faktura.service._common import _MAX_MONEY_AMOUNT
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.forening.errors import (
    AssociationMemberNotFoundError,
    DonorGiftNotFoundError,
    DuplicateMemberNumberError,
    InvalidForeningDataError,
)
from myntos.domain.forening.models import AssociationMember, DonorGift
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.chart import OPENING_JOURNAL_ID
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT
from myntos.domain.ledger.posting import quantize_money as _q2
from myntos.domain.ledger.statutory import today_in_norway

ZERO = Decimal("0.00")
_MAX_MEMBER_NUMBER_RETRIES: Final[int] = 5
_MAX_PG_INT32: Final[int] = 2_147_483_647
_MEMBER_IN_CHUNK_SIZE: Final[int] = 300
_CREDIT_SUMMARY_CHUNK_SIZE: Final[int] = 500


def _is_valid_pg_int32(value: int) -> bool:
    return 1 <= value <= _MAX_PG_INT32


async def _lock_open_company(db: AsyncSession, company: Company) -> int:
    """Lock an active (non-closed) ``Company`` row ``FOR NO KEY UPDATE``, or raise 404."""
    company_id = company.id
    locked = await db.scalar(
        select(Company.id)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .with_for_update(key_share=True)
    )
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    return company_id


# 2026 Norwegian Gaveinnberetning limits (skatteloven § 6-50).
GIFT_MIN_THRESHOLD_NOK = Decimal("500.00")
GIFT_MAX_DEDUCTION_NOK = Decimal("25000.00")

# Simplified-model momskompensasjon rates (forskrift § 8).
MOMSKOMP_MIN_COSTS_NOK = Decimal("100000.00")
MOMSKOMP_TIER1_LIMIT_NOK = Decimal("7000000.00")
MOMSKOMP_TIER1_RATE = Decimal("0.08")
MOMSKOMP_TIER2_RATE = Decimal("0.06")


def _check_money(
    value: Decimal,
    *,
    negative_msg: str,
    allow_zero: bool = True,
    zero_msg: str | None = None,
) -> Decimal:
    """Validate a finite, bounded, whole-øre monetary Decimal before quantizing."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidForeningDataError("beløpet må være et gyldig tall")
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidForeningDataError("beløpet er for stort")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise InvalidForeningDataError("beløpet har brøkdeler av et øre")
    if value < ZERO:
        raise InvalidForeningDataError(negative_msg)
    if not allow_zero and value == ZERO:
        raise InvalidForeningDataError(zero_msg or negative_msg)
    if value > _MAX_MONEY_AMOUNT:
        raise InvalidForeningDataError("beløpet er for stort")
    return _q2(value)


def _is_member_number_collision(error: IntegrityError) -> bool:
    raw = str(getattr(error, "orig", error)).lower()
    return "uq_forening_member_co_nr" in raw or (
        "member_number" in raw and ("unique" in raw or "duplicate" in raw)
    )


def mask_donor_identifier(raw: str | None) -> str | None:
    """Keep 9-digit orgnr as-is, and mask any 11-digit fnr/d-nummer before storage."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    digits = "".join(ch for ch in cleaned if ch.isascii() and ch.isdigit())
    if len(digits) == 11:
        return f"{digits[:6]}*****"
    if len(digits) == 9 and cleaned.replace(" ", "") == digits:
        return digits
    if len(cleaned) > 32:
        raise InvalidForeningDataError("Giver-ID kan være maks 32 tegn")
    return cleaned


# --- Data transfer structures -----------------------------------------------------------


@dataclass(frozen=True)
class DuesBatchItem:
    member_id: int
    member_number: str
    full_name: str
    party_id: int
    document_id: int
    amount_nok: Decimal


@dataclass(frozen=True)
class DuesBatchResult:
    year: int
    created_count: int
    skipped_count: int
    total_amount_nok: Decimal
    items: tuple[DuesBatchItem, ...]


@dataclass(frozen=True)
class DonorSummaryRow:
    donor_name: str
    donor_id_masked: str | None
    gift_count: int
    total_given_nok: Decimal
    qualifies: bool
    reportable_amount_nok: Decimal
    deductible_capped_nok: Decimal
    missing_identifier_warning: bool


@dataclass(frozen=True)
class GiftReportSummary:
    company_id: int
    financial_year: int
    min_threshold_nok: Decimal
    max_deduction_nok: Decimal
    total_gift_count: int
    total_gifts_nok: Decimal
    qualifying_donor_count: int
    total_reportable_nok: Decimal
    total_deductible_capped_nok: Decimal
    donors: tuple[DonorSummaryRow, ...]


@dataclass(frozen=True)
class MomskompensasjonResult:
    company_id: int
    financial_year: int
    ledger_operating_costs_nok: Decimal
    depreciation_excluded_nok: Decimal
    used_operating_costs_nok: Decimal
    deductions_nok: Decimal
    eligible_basis_nok: Decimal
    minimum_threshold_nok: Decimal
    meets_minimum_threshold: bool
    tier1_limit_nok: Decimal
    tier1_basis_nok: Decimal
    tier1_rate_percent: Decimal
    tier1_compensation_nok: Decimal
    tier2_basis_nok: Decimal
    tier2_rate_percent: Decimal
    tier2_compensation_nok: Decimal
    total_compensation_nok: Decimal


# --- Members CRUD -----------------------------------------------------------------------


async def _next_member_number(db: AsyncSession, company_id: int) -> str:
    count = int(
        (
            await db.scalar(
                select(func.count(AssociationMember.id)).where(
                    AssociationMember.company_id == company_id
                )
            )
        )
        or 0
    )
    candidate = count + 1
    existing = set(
        await db.scalars(
            select(AssociationMember.member_number).where(
                AssociationMember.company_id == company_id
            )
        )
    )
    while f"M-{candidate:04d}" in existing:
        candidate += 1
    return f"M-{candidate:04d}"


async def list_members(
    db: AsyncSession,
    *,
    company: Company,
    active_only: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> list[AssociationMember]:
    query = select(AssociationMember).where(AssociationMember.company_id == company.id)
    if active_only:
        query = query.where(AssociationMember.active.is_(True))
    query = query.order_by(AssociationMember.active.desc(), AssociationMember.member_number)
    if offset > 0:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
    return list(await db.scalars(query))


async def get_member(
    db: AsyncSession,
    *,
    company: Company,
    member_id: int,
    for_update: bool = False,
    populate_existing: bool = False,
) -> AssociationMember:
    if not _is_valid_pg_int32(member_id):
        raise AssociationMemberNotFoundError("finner ikke medlemmet")
    stmt = select(AssociationMember).where(
        AssociationMember.id == member_id,
        AssociationMember.company_id == company.id,
    )
    if for_update:
        stmt = stmt.with_for_update(key_share=True).execution_options(populate_existing=True)
    elif populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    row = await db.scalar(stmt)
    if row is None:
        raise AssociationMemberNotFoundError("finner ikke medlemmet")
    return row


async def create_member(
    db: AsyncSession,
    *,
    company: Company,
    full_name: str,
    member_number: str | None = None,
    email: str | None = None,
    party_id: int | None = None,
    tier_name: str = "Ordinær",
    annual_dues_nok: Decimal = ZERO,
    joined_on: date | None = None,
    active: bool = True,
) -> AssociationMember:
    name_clean = full_name.strip()
    if not name_clean:
        raise InvalidForeningDataError("Navn på medlemmet må fylles ut")
    dues = _check_money(
        annual_dues_nok,
        negative_msg="Årskontingent kan ikke være negativ",
        allow_zero=True,
    )
    if party_id is not None:
        party = await party_service.get_party(db, company=company, party_pk=party_id)
        if party.party_type is not PartyType.KUNDE:
            raise InvalidForeningDataError("Koblet part for medlem må være en kunde")

    cleaned_email = email.strip() if email and email.strip() else None
    cleaned_tier = tier_name.strip() or "Ordinær"
    resolved_joined = joined_on or today_in_norway()
    explicit_nr = member_number.strip() if member_number and member_number.strip() else None
    company_id = await _lock_open_company(db, company)

    if explicit_nr is not None:
        member = AssociationMember(
            company_id=company_id,
            member_number=explicit_nr,
            full_name=name_clean,
            email=cleaned_email,
            party_id=party_id,
            tier_name=cleaned_tier,
            annual_dues_nok=dues,
            joined_on=resolved_joined,
            active=active,
        )
        try:
            async with db.begin_nested():
                db.add(member)
                await db.flush()
        except IntegrityError as exc:
            if _is_member_number_collision(exc):
                raise DuplicateMemberNumberError(
                    f"Medlemsnummer {explicit_nr} er allerede i bruk i denne foreningen"
                ) from exc
            raise
        return member

    for attempt in range(_MAX_MEMBER_NUMBER_RETRIES):
        nr = await _next_member_number(db, company_id)
        member = AssociationMember(
            company_id=company_id,
            member_number=nr,
            full_name=name_clean,
            email=cleaned_email,
            party_id=party_id,
            tier_name=cleaned_tier,
            annual_dues_nok=dues,
            joined_on=resolved_joined,
            active=active,
        )
        try:
            async with db.begin_nested():
                db.add(member)
                await db.flush()
            return member
        except IntegrityError as exc:
            if not _is_member_number_collision(exc):
                raise
            if attempt == _MAX_MEMBER_NUMBER_RETRIES - 1:
                raise DuplicateMemberNumberError(
                    f"Medlemsnummer {nr} er allerede i bruk i denne foreningen"
                ) from exc
    raise AssertionError("unreachable")  # pragma: no cover


async def update_member(
    db: AsyncSession,
    *,
    company: Company,
    member_id: int,
    full_name: str | None = None,
    email: str | None = None,
    tier_name: str | None = None,
    annual_dues_nok: Decimal | None = None,
    active: bool | None = None,
) -> AssociationMember:
    await _lock_open_company(db, company)
    member = await get_member(db, company=company, member_id=member_id, for_update=True)
    if full_name is not None:
        cleaned = full_name.strip()
        if not cleaned:
            raise InvalidForeningDataError("Navn på medlemmet må fylles ut")
        member.full_name = cleaned
    if email is not None:
        member.email = email.strip() or None
    if tier_name is not None:
        member.tier_name = tier_name.strip() or "Ordinær"
    if annual_dues_nok is not None:
        member.annual_dues_nok = _check_money(
            annual_dues_nok,
            negative_msg="Årskontingent kan ikke være negativ",
            allow_zero=True,
        )
    if active is not None:
        member.active = active
    await db.flush()
    return member


async def delete_member(db: AsyncSession, *, company: Company, member_id: int) -> None:
    await _lock_open_company(db, company)
    member = await get_member(db, company=company, member_id=member_id, populate_existing=True)
    await db.delete(member)
    await db.flush()


# --- Batch Annual Dues (Kontingent) Draft Invoice Generator -----------------------------


async def generate_dues_draft_invoices(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    due_date: date | None = None,
    member_ids: Sequence[int] | None = None,
    note: str | None = None,
) -> DuesBatchResult:
    """Create exempt (VAT code '6' if VAT-registered, else '0') draft dues invoices."""
    if not 2000 <= year <= 2100:
        raise InvalidForeningDataError("Regnskapsår må være mellom 2000 og 2100")
    await _lock_open_company(db, company)
    members_raw: list[AssociationMember] = []
    if member_ids is not None:
        valid_ids = sorted({mid for mid in member_ids if _is_valid_pg_int32(mid)})
        if not valid_ids:
            raise InvalidForeningDataError("Fant ingen aktive medlemmer å fakturere kontingent for")
        for idx in range(0, len(valid_ids), _MEMBER_IN_CHUNK_SIZE):
            chunk_ids = valid_ids[idx : idx + _MEMBER_IN_CHUNK_SIZE]
            rows = await db.scalars(
                select(AssociationMember)
                .where(
                    AssociationMember.company_id == company.id,
                    AssociationMember.active.is_(True),
                    AssociationMember.id.in_(chunk_ids),
                )
                .order_by(AssociationMember.id.asc())
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
            members_raw.extend(rows)
    else:
        rows = await db.scalars(
            select(AssociationMember)
            .where(
                AssociationMember.company_id == company.id,
                AssociationMember.active.is_(True),
            )
            .order_by(AssociationMember.id.asc())
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        members_raw.extend(rows)
    members = sorted(members_raw, key=lambda m: m.member_number)

    if not members:
        raise InvalidForeningDataError("Fant ingen aktive medlemmer å fakturere kontingent for")

    ref_by_member = {m.id: f"KONTINGENT-{m.id}-{year}" for m in members}
    default_note_by_member = {
        m.id: note or f"Årskontingent {year} - medlemsnr. {m.member_number}" for m in members
    }
    existing_by_id: dict[int, SalesDocument] = {}
    for idx in range(0, len(members), _MEMBER_IN_CHUNK_SIZE):
        chunk = members[idx : idx + _MEMBER_IN_CHUNK_SIZE]
        chunk_refs = [ref_by_member[m.id] for m in chunk]
        chunk_numbers = [m.member_number for m in chunk]
        chunk_notes = list({default_note_by_member[m.id] for m in chunk})
        chunk_docs = await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.document_type == DocumentType.FAKTURA,
                or_(
                    SalesDocument.sales_order_reference.in_(chunk_refs),
                    (
                        SalesDocument.buyer_reference.in_(chunk_numbers)
                        & SalesDocument.note.in_(chunk_notes)
                    ),
                ),
            )
        )
        for doc_row in chunk_docs:
            existing_by_id[doc_row.id] = doc_row
    existing_docs = list(existing_by_id.values())
    issued_existing_ids = [d.id for d in existing_docs if d.status is InvoiceStatus.UTSTEDT]
    fully_credited_ids: set[int] = set()
    if issued_existing_ids:
        summaries: dict[int, faktura_service.CreditSummary] = {}
        for idx in range(0, len(issued_existing_ids), _CREDIT_SUMMARY_CHUNK_SIZE):
            chunk_doc_ids = issued_existing_ids[idx : idx + _CREDIT_SUMMARY_CHUNK_SIZE]
            summaries.update(
                await faktura_service.credit_summaries(db, chunk_doc_ids, company_id=company.id)
            )
        for doc_row in existing_docs:
            if doc_row.status is InvoiceStatus.UTSTEDT:
                summary = summaries.get(doc_row.id)
                if (
                    summary is not None
                    and summary.credited_amount >= invoice_totals(doc_row).payable > ZERO
                ):
                    fully_credited_ids.add(doc_row.id)

    active_existing = [d for d in existing_docs if d.id not in fully_credited_ids]
    billed_refs = {d.sales_order_reference for d in active_existing if d.sales_order_reference}
    billed_legacy_keys = {
        (d.buyer_reference, d.note)
        for d in active_existing
        if d.buyer_reference is not None and d.note is not None
    }

    today = today_in_norway()
    resolved_due = due_date or (today + timedelta(days=14))
    items: list[DuesBatchItem] = []
    skipped = 0
    skipped_duplicate = 0
    total = ZERO

    for member in members:
        if member.annual_dues_nok <= ZERO:
            skipped += 1
            continue

        period_ref = ref_by_member[member.id]
        period_note = default_note_by_member[member.id]
        if period_ref in billed_refs or (member.member_number, period_note) in billed_legacy_keys:
            skipped += 1
            skipped_duplicate += 1
            continue

        if member.party_id is None:
            party = await party_service.create_party(
                db,
                company=company,
                party_type=PartyType.KUNDE,
                name=member.full_name,
            )
            member.party_id = party.id
            await db.flush()

        # Exempt membership dues (mval. § 3-13): VAT-registered associations must
        # use reportable exempt code "6" so invoices do not stamp "ikke registrert
        # i Merverdiavgiftsregisteret" and exempt turnover appears on the MVA-melding.
        dues_tax_code = "6" if vatstatus.registered_on(company, today) else "0"
        draft = await faktura_service.create_draft(
            db,
            company=company,
            party_pk=member.party_id,
            buyer_is_business=False,
            delivery_date=today,
            due_date=resolved_due,
            buyer_reference=member.member_number,
            sales_order_reference=period_ref,
            note=period_note,
            lines=[
                LineInput(
                    description=f"Medlemskontingent {year} ({member.tier_name})",
                    quantity=Decimal("1"),
                    unit_price=member.annual_dues_nok,
                    tax_code=dues_tax_code,
                    unit_code="ANN",
                )
            ],
            today=today,
        )
        billed_refs.add(period_ref)
        items.append(
            DuesBatchItem(
                member_id=member.id,
                member_number=member.member_number,
                full_name=member.full_name,
                party_id=member.party_id,
                document_id=draft.id,
                amount_nok=member.annual_dues_nok,
            )
        )
        total = _q2(total + member.annual_dues_nok)

    if not items:
        if skipped_duplicate > 0:
            raise InvalidForeningDataError(
                f"Årskontingent for {year} er allerede fakturert for alle valgte medlemmer"
            )
        raise InvalidForeningDataError("Ingen valgte medlemmer har årskontingent større enn 0 kr")

    return DuesBatchResult(
        year=year,
        created_count=len(items),
        skipped_count=skipped,
        total_amount_nok=total,
        items=tuple(items),
    )


# --- Donor Gifts & Gaveinnberetning -----------------------------------------------------


async def list_gifts(
    db: AsyncSession,
    *,
    company: Company,
    financial_year: int | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[DonorGift]:
    query = select(DonorGift).where(DonorGift.company_id == company.id)
    if financial_year is not None:
        if not 2000 <= financial_year <= 2100:
            raise InvalidForeningDataError("Regnskapsår må være mellom 2000 og 2100")
        query = query.where(
            DonorGift.gift_date >= date(financial_year, 1, 1),
            DonorGift.gift_date <= date(financial_year, 12, 31),
        )
    query = query.order_by(DonorGift.gift_date.desc(), DonorGift.id.desc())
    if offset > 0:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
    return list(await db.scalars(query))


async def create_gift(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    donor_name: str,
    donor_id_masked: str | None,
    gift_date: date,
    amount_nok: Decimal,
    tax_deductible: bool = True,
    transaction_pk: int | None = None,
    notes: str | None = None,
) -> DonorGift:
    cleaned_name = donor_name.strip()
    if not cleaned_name:
        raise InvalidForeningDataError("Navn på giver må fylles ut")
    if not 2000 <= gift_date.year <= 2100:
        raise InvalidForeningDataError(f"datoen {gift_date.isoformat()} er utenfor gyldig område")
    amount = _check_money(
        amount_nok,
        negative_msg="Gavebeløp må være større enn null",
        allow_zero=False,
        zero_msg="Gavebeløp må være større enn null",
    )
    await _lock_open_company(db, company)

    if transaction_pk is not None:
        if not _is_valid_pg_int32(transaction_pk):
            raise InvalidForeningDataError("Finner ikke oppgitt bilag i dette selskapet")
        tx_exists = await db.scalar(
            select(Transaction.id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Transaction.id == transaction_pk, Journal.company_id == company.id)
        )
        if tx_exists is None:
            raise InvalidForeningDataError("Finner ikke oppgitt bilag i dette selskapet")

    gift = DonorGift(
        company_id=company.id,
        donor_name=cleaned_name,
        donor_id_masked=mask_donor_identifier(donor_id_masked),
        gift_date=gift_date,
        amount_nok=amount,
        tax_deductible=tax_deductible,
        transaction_pk=transaction_pk,
        notes=notes.strip() if notes and notes.strip() else None,
        created_by_user_id=user_id,
    )
    db.add(gift)
    await db.flush()
    return gift


async def delete_gift(db: AsyncSession, *, company: Company, gift_id: int) -> None:
    if not _is_valid_pg_int32(gift_id):
        raise DonorGiftNotFoundError("finner ikke gaven")
    await _lock_open_company(db, company)
    gift = await db.scalar(
        select(DonorGift)
        .where(DonorGift.id == gift_id, DonorGift.company_id == company.id)
        .execution_options(populate_existing=True)
    )
    if gift is None:
        raise DonorGiftNotFoundError("finner ikke gaven")
    await db.delete(gift)
    await db.flush()


async def compute_gaveinnberetning(
    db: AsyncSession, *, company: Company, financial_year: int
) -> GiftReportSummary:
    """Aggregate tax-deductible gifts per donor applying 500 kr min / 25 000 kr max limits."""
    gifts = await list_gifts(db, company=company, financial_year=financial_year)
    deductible_gifts = [g for g in gifts if g.tax_deductible]

    grouped: dict[tuple[str, str], list[DonorGift]] = defaultdict(list)
    for g in deductible_gifts:
        key = (
            (g.donor_id_masked or "").strip().lower(),
            g.donor_name.strip().lower(),
        )
        grouped[key].append(g)

    donors: list[DonorSummaryRow] = []
    total_gifts = ZERO
    total_reportable = ZERO
    total_deductible_capped = ZERO
    qualifying_count = 0

    for items in grouped.values():
        first = items[0]
        donor_sum = _q2(sum((i.amount_nok for i in items), ZERO))
        qualifies = donor_sum >= GIFT_MIN_THRESHOLD_NOK
        reportable = donor_sum if qualifies else ZERO
        capped = min(donor_sum, GIFT_MAX_DEDUCTION_NOK) if qualifies else ZERO
        if qualifies:
            qualifying_count += 1
        total_gifts = _q2(total_gifts + donor_sum)
        total_reportable = _q2(total_reportable + reportable)
        total_deductible_capped = _q2(total_deductible_capped + capped)
        donors.append(
            DonorSummaryRow(
                donor_name=first.donor_name,
                donor_id_masked=first.donor_id_masked,
                gift_count=len(items),
                total_given_nok=donor_sum,
                qualifies=qualifies,
                reportable_amount_nok=reportable,
                deductible_capped_nok=capped,
                missing_identifier_warning=qualifies and not first.donor_id_masked,
            )
        )

    donors.sort(key=lambda d: (-d.total_given_nok, d.donor_name.lower()))
    return GiftReportSummary(
        company_id=company.id,
        financial_year=financial_year,
        min_threshold_nok=GIFT_MIN_THRESHOLD_NOK,
        max_deduction_nok=GIFT_MAX_DEDUCTION_NOK,
        total_gift_count=len(deductible_gifts),
        total_gifts_nok=total_gifts,
        qualifying_donor_count=qualifying_count,
        total_reportable_nok=total_reportable,
        total_deductible_capped_nok=total_deductible_capped,
        donors=tuple(donors),
    )


# --- Momskompensasjon (Forenklet modell) ------------------------------------------------


async def calculate_momskompensasjon(
    db: AsyncSession,
    *,
    company: Company,
    financial_year: int,
    deductions_nok: Decimal = ZERO,
    override_operating_costs_nok: Decimal | None = None,
) -> MomskompensasjonResult:
    """Calculate Norwegian simplified-model momskompensasjon from booked operating costs."""
    if not 2000 <= financial_year <= 2100:
        raise InvalidForeningDataError("Regnskapsår må være mellom 2000 og 2100")
    deductions = _check_money(
        deductions_nok,
        negative_msg="Fradragsposter kan ikke være negative",
        allow_zero=True,
    )

    # Read posted cost accounts 4000-7999 (excluding IB). Depreciation 6000-6099 is separated.
    raw = (
        await db.execute(
            select(
                Account.account_number,
                func.coalesce(func.sum(TransactionLine.debit), 0),
                func.coalesce(func.sum(TransactionLine.credit), 0),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.financial_year == financial_year,
                Journal.journal_id != OPENING_JOURNAL_ID,
            )
            .group_by(Account.account_number)
        )
    ).all()

    operating_excl_depr = ZERO
    depreciation = ZERO
    for acc_no, deb, cred in raw:
        prefix = str(acc_no)[:2]
        if not (prefix.isascii() and prefix.isdigit()):
            continue
        cls = int(prefix)
        net = _q2(Decimal(str(deb)) - Decimal(str(cred)))
        if cls == 60:
            depreciation = _q2(depreciation + net)
        elif 40 <= cls <= 79:
            operating_excl_depr = _q2(operating_excl_depr + net)

    if override_operating_costs_nok is not None:
        used_costs = _check_money(
            override_operating_costs_nok,
            negative_msg="Driftskostnader kan ikke være negative",
            allow_zero=True,
        )
    else:
        used_costs = max(ZERO, operating_excl_depr)

    eligible_basis = max(ZERO, _q2(used_costs - deductions))
    meets_min = eligible_basis >= MOMSKOMP_MIN_COSTS_NOK

    if not meets_min:
        t1_basis = ZERO
        t1_comp = ZERO
        t2_basis = ZERO
        t2_comp = ZERO
        total_comp = ZERO
    else:
        t1_basis = min(eligible_basis, MOMSKOMP_TIER1_LIMIT_NOK)
        t2_basis = max(ZERO, _q2(eligible_basis - MOMSKOMP_TIER1_LIMIT_NOK))
        t1_comp = _q2(t1_basis * MOMSKOMP_TIER1_RATE)
        t2_comp = _q2(t2_basis * MOMSKOMP_TIER2_RATE)
        total_comp = _q2(t1_comp + t2_comp)

    return MomskompensasjonResult(
        company_id=company.id,
        financial_year=financial_year,
        ledger_operating_costs_nok=max(ZERO, operating_excl_depr),
        depreciation_excluded_nok=max(ZERO, depreciation),
        used_operating_costs_nok=used_costs,
        deductions_nok=deductions,
        eligible_basis_nok=eligible_basis,
        minimum_threshold_nok=MOMSKOMP_MIN_COSTS_NOK,
        meets_minimum_threshold=meets_min,
        tier1_limit_nok=MOMSKOMP_TIER1_LIMIT_NOK,
        tier1_basis_nok=t1_basis,
        tier1_rate_percent=Decimal("8.00"),
        tier1_compensation_nok=t1_comp,
        tier2_basis_nok=t2_basis,
        tier2_rate_percent=Decimal("6.00"),
        tier2_compensation_nok=t2_comp,
        total_compensation_nok=total_comp,
    )
