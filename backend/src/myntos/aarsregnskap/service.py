"""Database persistence and computation loader for årsregnskap (RR-0002).

Every query is scoped to ``company.id`` (docs/company-isolation.md).
Newly persisted or fetched :class:`AarsregnskapFiling` rows eagerly load
``documents`` via ``selectinload`` so serialization never hits lazy-loading
``MissingGreenlet`` errors in async sessions.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.aarsregnskap._loaders import (
    _board_members_from_snapshot as _board_members_from_snapshot,
)
from myntos.aarsregnskap._loaders import (
    _ledger_balances as _ledger_balances,
)
from myntos.aarsregnskap._loaders import (
    _load_fixed_asset_summary as _load_fixed_asset_summary,
)
from myntos.aarsregnskap._loaders import (
    _load_shareholder_summary as _load_shareholder_summary,
)
from myntos.aarsregnskap._loaders import (
    _register_year as _register_year,
)
from myntos.aarsregnskap.compute import (
    ALL_OVERRIDE_KEYS,
    BALANCE_LEAF_KEYS_SET,
    RESULT_LEAF_KEYS_SET,
    ComputedAarsregnskap,
    DraftInput,
    LedgerAccountBalance,
    _account_int,
    compute_aarsregnskap,
)
from myntos.aarsregnskap.compute.notes import exceeds_note_decimal_bounds
from myntos.aarsregnskap.compute.schema import MAX_TALLRESTRIKSJON
from myntos.aarsregnskap.errors import (
    AarsregnskapDocumentNotFoundError,
    AarsregnskapFilingNotFoundError,
    InvalidAarsregnskapDataError,
)
from myntos.aarsregnskap.models import (
    AarsregnskapDraft,
    AarsregnskapFiling,
    AarsregnskapFilingDocument,
)
from myntos.aarsregnskap.prior_import import ImportedAarsregnskapPrior
from myntos.core.amount_parse import (
    parse_optional_decimal,
    parse_optional_int,
    parse_strict_decimal,
)
from myntos.core.clock import utc_now
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company, FinancialYear
from myntos.storage.base import DocumentStorage


async def get_draft(db: AsyncSession, company: Company, year: int) -> AarsregnskapDraft | None:
    row: AarsregnskapDraft | None = await db.scalar(
        select(AarsregnskapDraft).where(
            AarsregnskapDraft.company_id == company.id,
            AarsregnskapDraft.year == year,
        )
    )
    return row


async def _lock_or_create_draft(
    db: AsyncSession, company: Company, year: int
) -> tuple[AarsregnskapDraft, bool]:
    """Lock or race-safely create ``AarsregnskapDraft(company_id, year)``."""
    stmt = (
        select(AarsregnskapDraft)
        .where(AarsregnskapDraft.company_id == company.id, AarsregnskapDraft.year == year)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    row = await db.scalar(stmt)
    if row is not None:
        return row, False
    created_here = False
    try:
        async with db.begin_nested():
            db.add(AarsregnskapDraft(company_id=company.id, year=year))
            await db.flush()
            created_here = True
    except IntegrityError:
        pass
    locked = await db.scalar(stmt)
    assert locked is not None  # noqa: S101
    return locked, created_here


async def upsert_draft(
    db: AsyncSession,
    company: Company,
    year: int,
    *,
    user_id: int | None,
    payload: dict[str, Any],
) -> AarsregnskapDraft:
    """Create or update the company's årsregnskap draft for ``year``."""
    if year < 1980 or year > 2100:
        raise InvalidAarsregnskapDataError("ugyldig regnskapsår")

    row, _ = await _lock_or_create_draft(db, company, year)

    bool_fields = (
        "small_company",
        "is_parent",
        "consolidated",
        "winding_up_accounts",
        "auditor_elected_out",
        "prepared_by_external_accountant",
        "external_accountant_assistance",
    )
    for field in bool_fields:
        if field in payload and payload[field] is not None:
            setattr(row, field, bool(payload[field]))

    str_fields = (
        ("confirming_representative", 70),
        ("contact_email", 70),
        ("board_place", 120),
        ("general_meeting_place", 120),
        ("general_meeting_chair", 120),
        ("general_meeting_cosigner", 120),
    )
    for field, limit in str_fields:
        if field in payload:
            raw = payload[field]
            cleaned = str(raw).strip()[:limit] if raw is not None else None
            setattr(row, field, cleaned or None)

    date_fields = ("approval_date", "board_meeting_date", "general_meeting_date")
    for field in date_fields:
        if field in payload:
            val = payload[field]
            if val is None or val == "":
                setattr(row, field, None)
            elif isinstance(val, datetime):
                setattr(row, field, val.date())
            elif isinstance(val, date):
                setattr(row, field, val)
            else:
                try:
                    setattr(row, field, date.fromisoformat(str(val)))
                except ValueError as err:
                    raise InvalidAarsregnskapDataError(f"ugyldig dato for {field}") from err

    if "dividend_proposed" in payload and payload["dividend_proposed"] is not None:
        try:
            div = parse_strict_decimal(payload["dividend_proposed"])
        except ValueError as err:
            raise InvalidAarsregnskapDataError("ugyldig beløp for foreslått utbytte") from err
        if div < Decimal("0"):
            raise InvalidAarsregnskapDataError("foreslått utbytte kan ikke være negativt")
        if div > Decimal(MAX_TALLRESTRIKSJON):
            raise InvalidAarsregnskapDataError("ugyldig beløp for foreslått utbytte")
        try:
            row.dividend_proposed = div.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except InvalidOperation as err:
            raise InvalidAarsregnskapDataError("ugyldig beløp for foreslått utbytte") from err

    if "board_members" in payload and payload["board_members"] is not None:
        members: list[dict[str, Any]] = []
        for entry in payload["board_members"][:20]:
            if isinstance(entry, dict):
                name = str(entry.get("name") or "").strip()[:120]
                role = str(entry.get("role") or "Styremedlem").strip()[:60]
                if name:
                    members.append({"name": name, "role": role})
        row.board_members = members

    if "prior_year_overrides" in payload and payload["prior_year_overrides"] is not None:
        cleaned_overrides: dict[str, int] = {}
        for key, raw_val in payload["prior_year_overrides"].items():
            if key not in ALL_OVERRIDE_KEYS:
                raise InvalidAarsregnskapDataError(f"ukjent linjekode i sammenligningstall: {key}")
            if raw_val is None or raw_val == "":
                continue
            if (
                isinstance(raw_val, bool)
                or (isinstance(raw_val, float) and not raw_val.is_integer())
                or (
                    isinstance(raw_val, Decimal)
                    and (not raw_val.is_finite() or raw_val != raw_val.to_integral_value())
                )
            ):
                raise InvalidAarsregnskapDataError(f"ugyldig heltall for sammenligningstall {key}")
            try:
                parsed_override = int(raw_val)
            except (TypeError, ValueError, OverflowError) as err:
                raise InvalidAarsregnskapDataError(
                    f"ugyldig heltall for sammenligningstall {key}"
                ) from err
            if abs(parsed_override) > MAX_TALLRESTRIKSJON:
                raise InvalidAarsregnskapDataError(
                    f"sammenligningstall for {key} overstiger maksgrense på 15 siffer"
                )
            cleaned_overrides[key] = parsed_override
        row.prior_year_overrides = cleaned_overrides

    if "account_mapping" in payload and payload["account_mapping"] is not None:
        if not isinstance(payload["account_mapping"], dict):
            raise InvalidAarsregnskapDataError("kontomapping må være et objekt")
        cleaned_mapping: dict[str, str] = {}
        for raw_acc, raw_target in payload["account_mapping"].items():
            acc = str(raw_acc).strip()
            if not acc or len(acc) > 16 or not acc.isascii() or not acc.replace("-", "").isdigit():
                raise InvalidAarsregnskapDataError(f"ugyldig kontonummer i kontomapping: {raw_acc}")
            if raw_target is None or str(raw_target).strip() == "":
                continue
            target = str(raw_target).strip()
            num = _account_int(acc)
            if num is not None and num >= 3000:
                if target not in RESULT_LEAF_KEYS_SET:
                    raise InvalidAarsregnskapDataError(
                        f"resultatkonto {acc} kan bare mappes til en resultatlinje (fikk {target})"
                    )
            elif num is not None and 1000 <= num <= 2999:
                if target not in BALANCE_LEAF_KEYS_SET:
                    raise InvalidAarsregnskapDataError(
                        f"balansekonto {acc} kan bare mappes til en balanselinje (fikk {target})"
                    )
            elif target not in RESULT_LEAF_KEYS_SET and target not in BALANCE_LEAF_KEYS_SET:
                raise InvalidAarsregnskapDataError(
                    f"ukjent Brønnøysund-linje i kontomapping: {target}"
                )
            cleaned_mapping[acc] = target
        row.account_mapping = cleaned_mapping

    if "notes" in payload and payload["notes"] is not None:
        if not isinstance(payload["notes"], dict):
            raise InvalidAarsregnskapDataError("noter må være et objekt")
        incoming_notes = dict(payload["notes"])
        int_note_keys = (
            "egne_aksjer_antall",
            "bundne_bankinnskudd",
            "gjeld_over_fem_aar",
            "pantstillelser_gjeld",
            "pantsatte_eiendeler_verdi",
            "garantiforpliktelser",
            "laan_til_styret",
            "laan_til_daglig_leder",
            "sikkerhet_styret",
            "sikkerhet_daglig_leder",
        )
        dec_note_keys = (
            "antall_aarsverk",
            "laan_rentesats_styret",
            "laan_rentesats_daglig_leder",
        )
        for key in int_note_keys:
            if key not in incoming_notes:
                continue
            raw_val = incoming_notes[key]
            if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
                incoming_notes[key] = None
                continue
            try:
                parsed_int = parse_optional_int(raw_val)
            except ValueError as err:
                raise InvalidAarsregnskapDataError(f"ugyldig beløp for {key}: {raw_val!r}") from err
            if parsed_int is not None and abs(parsed_int) > MAX_TALLRESTRIKSJON:
                raise InvalidAarsregnskapDataError(
                    f"beløp for {key} overstiger maksgrense på 15 siffer"
                )
            incoming_notes[key] = parsed_int
        for key in dec_note_keys:
            if key not in incoming_notes:
                continue
            raw_val = incoming_notes[key]
            if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
                incoming_notes[key] = None
                continue
            try:
                parsed_dec = parse_optional_decimal(raw_val)
            except ValueError as err:
                raise InvalidAarsregnskapDataError(f"ugyldig tall for {key}: {raw_val!r}") from err
            if parsed_dec is not None and exceeds_note_decimal_bounds(parsed_dec):
                raise InvalidAarsregnskapDataError(
                    f"verdi for {key} overstiger maks 9 siffer (inntil 2 desimaler)"
                )
            incoming_notes[key] = str(parsed_dec) if parsed_dec is not None else None
        merged_notes = dict(row.notes or {})
        merged_notes.update(incoming_notes)
        row.notes = merged_notes

    row.updated_by_user_id = user_id
    row.updated_at = utc_now()
    await db.flush()
    return row


async def apply_prior_year_import(
    db: AsyncSession,
    company: Company,
    year: int,
    *,
    user_id: int | None,
    imported: ImportedAarsregnskapPrior,
) -> AarsregnskapDraft:
    """Persist imported prior-year comparative figures and metadata hints on the draft."""
    if year < 1980 or year > 2100:
        raise InvalidAarsregnskapDataError("ugyldig regnskapsår")

    row, is_new = await _lock_or_create_draft(db, company, year)

    cleaned: dict[str, int] = {}
    for key, val in imported.prior_year_overrides.items():
        if key in ALL_OVERRIDE_KEYS:
            parsed_override = int(val)
            if abs(parsed_override) > MAX_TALLRESTRIKSJON:
                raise InvalidAarsregnskapDataError(
                    f"sammenligningstall for {key} overstiger maksgrense på 15 siffer"
                )
            cleaned[key] = parsed_override

    # If the company already has prior-year ledger postings in Myntos, zero out any
    # book-derived leaf lines absent from the imported statement so imported totals
    # are not mixed with stale prior-book balances.
    prior_fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == year - 1,
        )
    )
    if prior_fy is not None:
        pm = await _ledger_balances(db, company, year=year - 1)
        pc = await _ledger_balances(db, company, up_to=year - 1)
        if pm or pc:
            for key in (*RESULT_LEAF_KEYS_SET, *BALANCE_LEAF_KEYS_SET):
                cleaned.setdefault(key, 0)

    row.prior_year_overrides = cleaned

    # Apply metadata hints only when the draft is new or the target string is blank,
    # so re-importing prior-year figures never clobbers the user's own edits.
    if is_new:
        for bool_field in (
            "small_company",
            "is_parent",
            "consolidated",
            "auditor_elected_out",
            "prepared_by_external_accountant",
            "external_accountant_assistance",
        ):
            if bool_field in imported.draft_hints and isinstance(
                imported.draft_hints[bool_field], bool
            ):
                setattr(row, bool_field, imported.draft_hints[bool_field])

    for str_field, limit in (("confirming_representative", 70), ("contact_email", 70)):
        hint = imported.draft_hints.get(str_field)
        if hint and not getattr(row, str_field):
            setattr(row, str_field, str(hint).strip()[:limit] or None)

    if imported.note_hints:
        merged_notes = dict(row.notes or {})
        for k, v in imported.note_hints.items():
            if not merged_notes.get(k):
                merged_notes[k] = v
        row.notes = merged_notes

    row.updated_by_user_id = user_id
    row.updated_at = utc_now()
    await db.flush()
    return row


async def build_computed(
    db: AsyncSession,
    company: Company,
    year: int,
    *,
    today: date | None = None,
) -> ComputedAarsregnskap:
    """Load ledger balances, draft settings, and linked registers, and compute årsregnskap."""
    fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == year,
        )
    )
    prior_fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == year - 1,
        )
    )
    start_date = fy.start_date if fy is not None else date(year, 1, 1)
    end_date = fy.end_date if fy is not None else date(year, 12, 31)
    year_closed = fy is not None and fy.closed_at is not None

    curr_movements = await _ledger_balances(db, company, year=year)
    curr_cumulative = await _ledger_balances(db, company, up_to=year)

    prior_movements: list[LedgerAccountBalance] | None = None
    prior_cumulative: list[LedgerAccountBalance] | None = None
    if prior_fy is not None:
        pm = await _ledger_balances(db, company, year=year - 1)
        pc = await _ledger_balances(db, company, up_to=year - 1)
        if pm or pc:
            prior_movements = pm
            prior_cumulative = pc

    draft_row = await get_draft(db, company, year)
    inherited_mapping: dict[str, str] = {}
    if draft_row is None or not draft_row.account_mapping:
        prior_draft = await get_draft(db, company, year - 1)
        if prior_draft is not None and prior_draft.account_mapping:
            inherited_mapping = dict(prior_draft.account_mapping)
    snapshot = await ledger_service.get_register_snapshot(db, company=company)
    unit = snapshot.unit if snapshot is not None and isinstance(snapshot.unit, dict) else {}

    if draft_row is not None:
        draft_input = DraftInput(
            small_company=draft_row.small_company,
            is_parent=draft_row.is_parent,
            consolidated=draft_row.consolidated,
            winding_up_accounts=draft_row.winding_up_accounts,
            auditor_elected_out=draft_row.auditor_elected_out,
            prepared_by_external_accountant=draft_row.prepared_by_external_accountant,
            external_accountant_assistance=draft_row.external_accountant_assistance,
            approval_date=draft_row.approval_date,
            confirming_representative=draft_row.confirming_representative,
            contact_email=draft_row.contact_email,
            board_meeting_date=draft_row.board_meeting_date,
            board_place=draft_row.board_place,
            board_members=tuple(draft_row.board_members or ()),
            general_meeting_date=draft_row.general_meeting_date,
            general_meeting_place=draft_row.general_meeting_place,
            general_meeting_chair=draft_row.general_meeting_chair,
            general_meeting_cosigner=draft_row.general_meeting_cosigner,
            dividend_proposed=draft_row.dividend_proposed,
            prior_year_overrides=dict(draft_row.prior_year_overrides or {}),
            account_mapping=dict(draft_row.account_mapping or inherited_mapping),
            notes=dict(draft_row.notes or {}),
        )
    else:
        # Sensible defaults from Enhetsregisteret snapshot when no draft saved yet.
        default_board = _board_members_from_snapshot(unit)
        default_place = (
            str(unit.get("business_city") or unit.get("postal_city") or "").strip() or None
        )
        draft_input = DraftInput(
            winding_up_accounts=company.wound_up_on is not None
            and company.wound_up_on.year == year,
            board_place=default_place,
            board_members=default_board,
            general_meeting_place=default_place,
            account_mapping=inherited_mapping,
        )

    shareholders, share_count, par_value = await _load_shareholder_summary(db, company, year)
    fixed_assets = await _load_fixed_asset_summary(db, company, year)
    brreg_last_submitted_year = _register_year(unit.get("last_submitted_annual_accounts"))

    return compute_aarsregnskap(
        company=company,
        year=year,
        start_date=start_date,
        end_date=end_date,
        year_closed=year_closed,
        current_movements=curr_movements,
        current_cumulative=curr_cumulative,
        prior_movements=prior_movements,
        prior_cumulative=prior_cumulative,
        draft=draft_input,
        shareholders=shareholders,
        share_count=share_count,
        par_value=par_value,
        fixed_assets=fixed_assets,
        today=today,
        brreg_last_submitted_year=brreg_last_submitted_year,
    )


# --- Filings and archived documents -----------------------------------------


async def list_filings(
    db: AsyncSession, company: Company, *, year: int | None = None
) -> list[AarsregnskapFiling]:
    query = (
        select(AarsregnskapFiling)
        .options(selectinload(AarsregnskapFiling.documents))
        .where(AarsregnskapFiling.company_id == company.id)
        .order_by(AarsregnskapFiling.created_at.desc(), AarsregnskapFiling.id.desc())
    )
    if year is not None:
        query = query.where(AarsregnskapFiling.year == year)
    return list(await db.scalars(query))


async def get_filing(
    db: AsyncSession, company: Company, filing_id: int, *, lock: bool = False
) -> AarsregnskapFiling:
    query = (
        select(AarsregnskapFiling)
        .options(selectinload(AarsregnskapFiling.documents))
        .where(
            AarsregnskapFiling.id == filing_id,
            AarsregnskapFiling.company_id == company.id,
        )
        .execution_options(populate_existing=True)
    )
    if lock:
        query = query.with_for_update(of=AarsregnskapFiling)
    row: AarsregnskapFiling | None = await db.scalar(query)
    if row is None:
        raise AarsregnskapFilingNotFoundError("finner ikke årsregnskapsinnsendingen")
    return row


async def create_filing(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    status: str,
    auth_method: str,
    altinn_instance_id: str | None,
    hovedskjema_data_id: str | None,
    underskjema_data_id: str | None,
    altinn_portal_url: str | None,
    content_hash: str,
    aarsresultat: Decimal,
    sum_eiendeler: Decimal,
    sum_egenkapital: Decimal,
    fastsettelsedato: date | None,
    bekreftende_representant: str | None,
    hovedskjema_xml: str,
    underskjema_xml: str,
    validation_issues: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    created_by_user_id: int | None,
    locked_at: datetime | None = None,
    signed_by_user_id: int | None = None,
    signed_by_name: str | None = None,
    signed_at: datetime | None = None,
    receipt_received_at: datetime | None = None,
    error: str | None = None,
) -> AarsregnskapFiling:
    filing = AarsregnskapFiling(
        company_id=company.id,
        year=year,
        status=status,
        auth_method=auth_method,
        altinn_instance_id=altinn_instance_id,
        hovedskjema_data_id=hovedskjema_data_id,
        underskjema_data_id=underskjema_data_id,
        altinn_portal_url=altinn_portal_url,
        content_hash=content_hash,
        aarsresultat=aarsresultat,
        sum_eiendeler=sum_eiendeler,
        sum_egenkapital=sum_egenkapital,
        fastsettelsedato=fastsettelsedato,
        bekreftende_representant=bekreftende_representant,
        hovedskjema_xml=hovedskjema_xml,
        underskjema_xml=underskjema_xml,
        validation_issues=validation_issues,
        findings=findings,
        created_by_user_id=created_by_user_id,
        locked_at=locked_at,
        signed_by_user_id=signed_by_user_id,
        signed_by_name=signed_by_name,
        signed_at=signed_at,
        receipt_received_at=receipt_received_at,
        error=error[:1000] if error else None,
    )
    db.add(filing)
    await db.flush()
    return await get_filing(db, company, filing.id)


async def archive_document(
    db: AsyncSession,
    storage: DocumentStorage | None = None,
    *,
    company: Company,
    filing: AarsregnskapFiling,
    document_type: str,
    filename: str,
    content_type: str,
    content: bytes,
    external_document_id: str | None = None,
    storage_key: str | None = None,
) -> AarsregnskapFilingDocument:
    """Persist bytes to ``DocumentStorage`` (or attach a pre-uploaded key) to ``filing``.

    When callers pre-upload blobs outside any database transaction (avoiding R2
    I/O while holding uncommitted DB writes), pass ``storage_key`` so this helper
    only persists the DB row without calling ``storage.save()``.
    """
    if filing.company_id != company.id:
        raise AarsregnskapFilingNotFoundError("finner ikke innsendingen for årsregnskapet")
    # Avoid duplicating an identical document_type + sha256 if status is polled twice.
    digest = hashlib.sha256(content).hexdigest()
    existing = await db.scalar(
        select(AarsregnskapFilingDocument).where(
            AarsregnskapFilingDocument.filing_id == filing.id,
            AarsregnskapFilingDocument.document_type == document_type,
            AarsregnskapFilingDocument.sha256 == digest,
        )
    )
    if existing is not None:
        return existing

    if storage_key is not None:
        resolved_storage_key = storage_key.strip()
        if not resolved_storage_key:
            raise ValueError("storage_key must be non-empty when provided")
    else:
        if storage is None:
            raise ValueError("storage is required when storage_key is not pre-uploaded")
        resolved_storage_key = await storage.save(
            content=content,
            filename=filename,
            content_type=content_type,
        )
    doc = AarsregnskapFilingDocument(
        filing_id=filing.id,
        document_type=document_type,
        external_document_id=external_document_id,
        filename=filename,
        content_type=content_type,
        byte_size=len(content),
        sha256=digest,
        storage_key=resolved_storage_key,
    )
    db.add(doc)
    await db.flush()
    return doc


async def get_filing_document(
    db: AsyncSession, company: Company, filing_id: int, document_type: str
) -> AarsregnskapFilingDocument:
    filing = await get_filing(db, company, filing_id)
    for doc in reversed(filing.documents):
        if doc.document_type == document_type:
            return doc
    raise AarsregnskapDocumentNotFoundError(
        f"finner ikke dokument av typen «{document_type}» for denne innsendingen"
    )
