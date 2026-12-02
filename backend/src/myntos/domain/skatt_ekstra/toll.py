"""Customs declarations (tolldeklarasjoner) and reverse-charge import VAT (codes 81-85).

Norwegian VAT-registered businesses self-assess import VAT on their MVA-melding
(merverdiavgiftsloven § 11-1 annet ledd) based on Tolletaten's customs
declarations rather than paying VAT at the border:

- ``81``: 25 % import of goods with right to deduct (nets to 0, reported twice)
- ``82``: 25 % import of goods without right to deduct (owed, booked as cost)
- ``83``: 15 % import of goods (food) with right to deduct
- ``84``: 15 % import of goods (food) without right to deduct
- ``85``: 0 % import of VAT-exempt goods (reported with basis, 0 VAT)

Booking posts a balanced ``BILAG`` voucher using a memo cost-account basis pair
(so the foreign supplier invoice is not double-counted in cost of goods) with
SAF-T ``TaxInformation`` on the debit basis line and reverse-charge postings to
``2711`` (deductible input import VAT) and ``2700`` (output import VAT), ensuring
exact agreement between the ledger, ``MVA-melding``, and VAT reconciliation.
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import extract, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.bank import camt
from myntos.domain.bank.errors import InvalidBankStatementError
from myntos.domain.ledger import period_locks, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import OUTPUT_VAT_ACCOUNT
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import Account, Company, Transaction, TransactionLine
from myntos.domain.mva.errors import NotVatRegisteredError
from myntos.domain.skatt_ekstra._common import (
    ZERO,
    check_money,
    ensure_bilag_journal,
    ensure_import_vat_account,
    parse_csv_rows,
    parse_decimal_text,
)
from myntos.domain.skatt_ekstra.errors import (
    CustomsDeclarationNotFoundError,
    CustomsDeclarationStateError,
    DuplicateCustomsDeclarationError,
    InvalidCustomsDeclarationError,
)
from myntos.domain.skatt_ekstra.models import (
    CUSTOMS_MVA_CODES,
    CUSTOMS_STATUSES,
    CustomsDeclaration,
)

logger = logging.getLogger(__name__)

CUSTOMS_RATES: dict[str, Decimal] = {
    "81": Decimal("0.25"),
    "82": Decimal("0.25"),
    "83": Decimal("0.15"),
    "84": Decimal("0.15"),
    "85": Decimal("0.00"),
}

DEDUCTIBLE_CUSTOMS_CODES: frozenset[str] = frozenset({"81", "83"})

CUSTOMS_VOUCHER_TYPE = "tolldeklarasjon"


@dataclass(frozen=True)
class ParsedCustomsRow:
    """One declaration parsed from a Tolletaten XML or CSV file."""

    row_number: int
    declaration_number: str
    declaration_date: date
    supplier_name: str
    currency: str
    customs_value_nok: Decimal
    mva_code: str
    vat_amount_nok: Decimal
    freight_duty_nok: Decimal


@dataclass(frozen=True)
class CustomsImportRowResult:
    """Validation or import outcome for one parsed row."""

    row_number: int
    declaration_number: str
    status: str  # "imported" | "preview" | "skipped_duplicate" | "error"
    message: str
    declaration_id: int | None = None
    mva_code: str | None = None
    customs_value_nok: Decimal | None = None
    vat_amount_nok: Decimal | None = None


@dataclass(frozen=True)
class CustomsImportResult:
    """Summary of a Tolletaten XML/CSV import or dry-run preview."""

    source_format: str  # "xml" | "csv"
    dry_run: bool
    total_rows: int
    imported_count: int
    skipped_count: int
    error_count: int
    rows: tuple[CustomsImportRowResult, ...]


def validate_customs_code(code: str) -> str:
    """Validate SAF-T import VAT code (81-85)."""
    cleaned = code.strip()
    if cleaned not in CUSTOMS_RATES:
        allowed = ", ".join(CUSTOMS_MVA_CODES)
        raise InvalidCustomsDeclarationError(
            f"ugyldig mva-kode for tolldeklarasjon: {code!r}. Gyldige koder er {allowed}"
        )
    return cleaned


def compute_customs_vat(customs_value_nok: Decimal, mva_code: str) -> Decimal:
    """Compute import VAT in NOK rounded to whole øre from customs value and code 81-85."""
    checked_code = validate_customs_code(mva_code)
    try:
        checked_value = check_money(customs_value_nok, field_name="tollverdi", allow_zero=False)
    except ValueError as error:
        raise InvalidCustomsDeclarationError(str(error)) from error
    rate = CUSTOMS_RATES[checked_code]
    return posting.compute_tax(checked_value, rate)


def _validate_currency(currency: str) -> str:
    cleaned = currency.strip().upper()
    if len(cleaned) != 3 or not cleaned.isalpha():
        raise InvalidCustomsDeclarationError(
            f"valutakode må være tre bokstaver (f.eks. NOK, EUR, USD), ikke {currency!r}"
        )
    return cleaned


async def list_declarations(
    db: AsyncSession,
    *,
    company: Company,
    year: int | None = None,
    status: str | None = None,
) -> list[CustomsDeclaration]:
    """List customs declarations strictly scoped to ``company``."""
    query = select(CustomsDeclaration).where(CustomsDeclaration.company_id == company.id)
    if year is not None:
        query = query.where(extract("year", CustomsDeclaration.declaration_date) == year)
    if status is not None and status.strip():
        cleaned_status = status.strip()
        if cleaned_status not in CUSTOMS_STATUSES:
            raise InvalidCustomsDeclarationError(f"ugyldig statusfilter: {status!r}")
        query = query.where(CustomsDeclaration.status == cleaned_status)
    rows = await db.scalars(
        query.order_by(CustomsDeclaration.declaration_date.desc(), CustomsDeclaration.id.desc())
    )
    return list(rows)


async def get_declaration(
    db: AsyncSession, *, company: Company, declaration_id: int
) -> CustomsDeclaration:
    """Fetch one customs declaration belonging to ``company``, or 404."""
    row = await db.scalar(
        select(CustomsDeclaration).where(
            CustomsDeclaration.id == declaration_id,
            CustomsDeclaration.company_id == company.id,
        )
    )
    if row is None:
        raise CustomsDeclarationNotFoundError("finner ikke tolldeklarasjonen")
    return row


async def create_declaration(
    db: AsyncSession,
    *,
    company: Company,
    declaration_number: str,
    declaration_date: date,
    supplier_name: str,
    currency: str = "NOK",
    customs_value_nok: Decimal,
    mva_code: str,
    freight_duty_nok: Decimal = ZERO,
    created_by_user_id: int | None = None,
) -> CustomsDeclaration:
    """Register a manual customs declaration before booking its import VAT voucher."""
    cleaned_number = declaration_number.strip()
    if not cleaned_number:
        raise InvalidCustomsDeclarationError("deklarasjonsnummer kan ikke være tomt")
    cleaned_supplier = supplier_name.strip()
    if not cleaned_supplier:
        raise InvalidCustomsDeclarationError("leverandørnavn kan ikke være tomt")
    checked_currency = _validate_currency(currency)
    checked_code = validate_customs_code(mva_code)
    try:
        checked_value = check_money(customs_value_nok, field_name="tollverdi", allow_zero=False)
        checked_freight = check_money(freight_duty_nok, field_name="frakt og toll", allow_zero=True)
    except ValueError as error:
        raise InvalidCustomsDeclarationError(str(error)) from error

    vat_amount = compute_customs_vat(checked_value, checked_code)
    row = CustomsDeclaration(
        company_id=company.id,
        declaration_number=cleaned_number[:64],
        declaration_date=declaration_date,
        supplier_name=cleaned_supplier[:255],
        currency=checked_currency,
        customs_value_nok=checked_value,
        mva_code=checked_code,
        vat_amount_nok=vat_amount,
        freight_duty_nok=checked_freight,
        status="registrert",
        transaction_pk=None,
        created_by_user_id=created_by_user_id,
        created_at=utc_now(),
    )
    db.add(row)
    try:
        await db.flush()
    except IntegrityError as error:
        raise DuplicateCustomsDeclarationError(
            f"tolldeklarasjon {cleaned_number!r} er allerede registrert for dette selskapet"
        ) from error
    return row


def _parse_date_text(raw: str) -> date | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y%m%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _child_text(element: ET.Element, *candidates: str) -> str:
    wanted = {c.lower() for c in candidates}
    for child in element.iter():
        if child is element:
            continue
        if _local_tag(child.tag) in wanted and child.text and child.text.strip():
            return child.text.strip()
    return ""


def _resolve_mva_code_hint(raw_code: str, raw_rate: str, default_code: str) -> str:
    code = raw_code.strip()
    if code in CUSTOMS_RATES:
        return code
    rate_clean = raw_rate.strip().replace("%", "").replace(",", ".")
    if rate_clean in {"25", "25.0", "25.00", "0.25"}:
        return "81"
    if rate_clean in {"15", "15.0", "15.00", "0.15"}:
        return "83"
    if rate_clean in {"0", "0.0", "0.00"}:
        return "85"
    return default_code


def _parse_tolletaten_xml(
    raw_bytes: bytes, *, default_mva_code: str
) -> list[tuple[int, ParsedCustomsRow | str]]:
    # Parse via Expat with DTD/ENTITY declarations refused regardless of XML
    # encoding (UTF-8, UTF-16LE/BE, etc.), preventing ASCII substring bypasses.
    try:
        root = camt.parse_xml_strict(raw_bytes)
    except InvalidBankStatementError as error:
        raise InvalidCustomsDeclarationError(
            f"kunne ikke lese XML-filen fra Tolletaten: {error}"
        ) from error

    decl_tags = {"deklarasjon", "tolldeklarasjon", "declaration", "customsdeclaration"}
    nodes = [el for el in root.iter() if _local_tag(el.tag) in decl_tags]
    if not nodes:
        raise InvalidCustomsDeclarationError(
            "fant ingen <Deklarasjon>- eller <Declaration>-elementer i XML-filen"
        )

    parsed: list[tuple[int, ParsedCustomsRow | str]] = []
    for idx, node in enumerate(nodes, start=1):
        decl_no = _child_text(
            node, "deklarasjonsnummer", "declarationnumber", "referanse", "nummer"
        )
        if not decl_no:
            eksp = _child_text(node, "ekspedisjonsnummer", "ekspedisjonsenhet")
            lope = _child_text(node, "lopenummer", "loepenummer")
            if eksp and lope:
                decl_no = f"{eksp}-{lope}"
        raw_date = _child_text(
            node, "deklarasjonsdato", "fortollingsdato", "declarationdate", "dato"
        )
        supplier = (
            _child_text(node, "avsender", "leverandor", "leverandoer", "suppliername", "sender")
            or "Ukjent utenlandsk leverandør"
        )
        currency = _child_text(node, "valuta", "valutakode", "currency") or "NOK"
        raw_value = _child_text(
            node, "tollverdi", "tollverdinok", "statistiskverdi", "customsvalue", "grunnlag"
        )
        raw_code = _child_text(node, "mvakode", "mva_kode", "taxcode", "mvacode")
        raw_rate = _child_text(node, "mvasats", "sats", "vatrate")
        raw_freight = (
            _child_text(node, "fraktogtoll", "frakt_toll_nok", "toll", "freightduty") or "0"
        )

        parsed_date = _parse_date_text(raw_date)
        parsed_value = parse_decimal_text(raw_value, max_decimals=2)
        parsed_freight = parse_decimal_text(raw_freight, max_decimals=2)
        mva_code = _resolve_mva_code_hint(raw_code, raw_rate, default_mva_code)

        if not decl_no:
            parsed.append((idx, "mangler deklarasjonsnummer"))
            continue
        if parsed_date is None:
            parsed.append((idx, f"ugyldig eller manglende dato for {decl_no}"))
            continue
        if parsed_value is None or parsed_value <= ZERO:
            parsed.append((idx, f"ugyldig tollverdi for {decl_no}"))
            continue
        if parsed_freight is None or parsed_freight < ZERO:
            parsed.append((idx, f"ugyldig frakt/toll-beløp for {decl_no}"))
            continue
        if mva_code not in CUSTOMS_RATES:
            parsed.append((idx, f"ugyldig mva-kode {mva_code!r} for {decl_no}"))
            continue
        cur = currency.strip().upper()
        if len(cur) != 3 or not cur.isalpha():
            cur = "NOK"
        vat_nok = compute_customs_vat(parsed_value, mva_code)
        parsed.append(
            (
                idx,
                ParsedCustomsRow(
                    row_number=idx,
                    declaration_number=decl_no[:64],
                    declaration_date=parsed_date,
                    supplier_name=supplier[:255],
                    currency=cur,
                    customs_value_nok=parsed_value.quantize(Decimal("0.01")),
                    mva_code=mva_code,
                    vat_amount_nok=vat_nok,
                    freight_duty_nok=parsed_freight.quantize(Decimal("0.01")),
                ),
            )
        )
    return parsed


def _pick(row: dict[str, str], *keys: str) -> str:
    for key in keys:
        val = row.get(key)
        if val:
            return val
    return ""


def _parse_tolletaten_csv(
    raw_bytes: bytes, *, default_mva_code: str
) -> list[tuple[int, ParsedCustomsRow | str]]:
    headers, rows = parse_csv_rows(raw_bytes)
    if not headers or not rows:
        raise InvalidCustomsDeclarationError("CSV-filen er tom eller mangler gyldig overskriftsrad")

    parsed: list[tuple[int, ParsedCustomsRow | str]] = []
    for idx, row in enumerate(rows, start=1):
        decl_no = _pick(
            row, "deklarasjonsnummer", "declaration_number", "referanse", "nummer", "nr"
        )
        raw_date = _pick(row, "deklarasjonsdato", "fortollingsdato", "declaration_date", "dato")
        supplier = (
            _pick(row, "leverandor", "avsender", "supplier_name", "supplier", "navn")
            or "Ukjent utenlandsk leverandør"
        )
        currency = _pick(row, "valuta", "valutakode", "currency") or "NOK"
        raw_value = _pick(
            row,
            "tollverdi_nok",
            "tollverdi",
            "customs_value_nok",
            "customs_value",
            "statistisk_verdi",
            "grunnlag",
        )
        raw_code = _pick(row, "mva_kode", "mvakode", "mva", "mva_code", "tax_code")
        raw_rate = _pick(row, "mva_sats", "sats", "vat_rate")
        raw_freight = (
            _pick(row, "frakt_toll_nok", "frakt_og_toll", "freight_duty_nok", "toll") or "0"
        )

        parsed_date = _parse_date_text(raw_date)
        parsed_value = parse_decimal_text(raw_value, max_decimals=2)
        parsed_freight = parse_decimal_text(raw_freight, max_decimals=2)
        mva_code = _resolve_mva_code_hint(raw_code, raw_rate, default_mva_code)

        if not decl_no:
            parsed.append((idx, "mangler deklarasjonsnummer"))
            continue
        if parsed_date is None:
            parsed.append((idx, f"ugyldig eller manglende dato for {decl_no}"))
            continue
        if parsed_value is None or parsed_value <= ZERO:
            parsed.append((idx, f"ugyldig tollverdi for {decl_no}"))
            continue
        if parsed_freight is None or parsed_freight < ZERO:
            parsed.append((idx, f"ugyldig frakt/toll-beløp for {decl_no}"))
            continue
        if mva_code not in CUSTOMS_RATES:
            parsed.append((idx, f"ugyldig mva-kode {mva_code!r} for {decl_no}"))
            continue
        cur = currency.strip().upper()
        if len(cur) != 3 or not cur.isalpha():
            cur = "NOK"
        vat_nok = compute_customs_vat(parsed_value, mva_code)
        parsed.append(
            (
                idx,
                ParsedCustomsRow(
                    row_number=idx,
                    declaration_number=decl_no[:64],
                    declaration_date=parsed_date,
                    supplier_name=supplier[:255],
                    currency=cur,
                    customs_value_nok=parsed_value.quantize(Decimal("0.01")),
                    mva_code=mva_code,
                    vat_amount_nok=vat_nok,
                    freight_duty_nok=parsed_freight.quantize(Decimal("0.01")),
                ),
            )
        )
    return parsed


async def import_declarations(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    default_mva_code: str = "81",
    dry_run: bool = False,
    created_by_user_id: int | None = None,
) -> CustomsImportResult:
    """Import customs declarations from a Tolletaten XML or CSV upload."""
    if not raw_bytes or not raw_bytes.strip():
        raise InvalidCustomsDeclarationError("filen er tom")
    checked_default = validate_customs_code(default_mva_code)

    stripped = raw_bytes.lstrip(b"\xef\xbb\xbf \t\r\n")
    is_xml = stripped.startswith(b"<")
    source_format = "xml" if is_xml else "csv"
    parsed_items = (
        _parse_tolletaten_xml(raw_bytes, default_mva_code=checked_default)
        if is_xml
        else _parse_tolletaten_csv(raw_bytes, default_mva_code=checked_default)
    )

    existing_numbers = set(
        await db.scalars(
            select(CustomsDeclaration.declaration_number).where(
                CustomsDeclaration.company_id == company.id
            )
        )
    )
    seen_in_file: set[str] = set()

    results: list[CustomsImportRowResult] = []
    imported_count = 0
    skipped_count = 0
    error_count = 0

    for row_no, item in parsed_items:
        if isinstance(item, str):
            error_count += 1
            results.append(
                CustomsImportRowResult(
                    row_number=row_no,
                    declaration_number="",
                    status="error",
                    message=item,
                )
            )
            continue

        if item.declaration_number in existing_numbers or item.declaration_number in seen_in_file:
            skipped_count += 1
            results.append(
                CustomsImportRowResult(
                    row_number=row_no,
                    declaration_number=item.declaration_number,
                    status="skipped_duplicate",
                    message="deklarasjonsnummeret finnes allerede",
                    mva_code=item.mva_code,
                    customs_value_nok=item.customs_value_nok,
                    vat_amount_nok=item.vat_amount_nok,
                )
            )
            continue

        seen_in_file.add(item.declaration_number)
        if dry_run:
            results.append(
                CustomsImportRowResult(
                    row_number=row_no,
                    declaration_number=item.declaration_number,
                    status="preview",
                    message="klar for import",
                    mva_code=item.mva_code,
                    customs_value_nok=item.customs_value_nok,
                    vat_amount_nok=item.vat_amount_nok,
                )
            )
            continue

        created = await create_declaration(
            db,
            company=company,
            declaration_number=item.declaration_number,
            declaration_date=item.declaration_date,
            supplier_name=item.supplier_name,
            currency=item.currency,
            customs_value_nok=item.customs_value_nok,
            mva_code=item.mva_code,
            freight_duty_nok=item.freight_duty_nok,
            created_by_user_id=created_by_user_id,
        )
        imported_count += 1
        results.append(
            CustomsImportRowResult(
                row_number=row_no,
                declaration_number=created.declaration_number,
                status="imported",
                message="registrert",
                declaration_id=created.id,
                mva_code=created.mva_code,
                customs_value_nok=created.customs_value_nok,
                vat_amount_nok=created.vat_amount_nok,
            )
        )

    logger.info(
        "Customs import (%s, dry_run=%s) processed %d rows for company %d",
        source_format,
        dry_run,
        len(parsed_items),
        company.id,
    )
    return CustomsImportResult(
        source_format=source_format,
        dry_run=dry_run,
        total_rows=len(parsed_items),
        imported_count=imported_count,
        skipped_count=skipped_count,
        error_count=error_count,
        rows=tuple(results),
    )


def _require_active_account(accounts: dict[str, Account], number: str, label: str) -> Account:
    cleaned = number.strip()
    account = accounts.get(cleaned)
    if account is None:
        raise InvalidCustomsDeclarationError(f"{label} {cleaned!r} finnes ikke i kontoplanen")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen, eller velg en annen"
        )
    return account


async def book_declaration(
    db: AsyncSession,
    *,
    company: Company,
    declaration_id: int,
    cost_account_number: str = "4000",
    contra_account_number: str = "2400",
    created_by_user_id: int | None = None,
) -> tuple[CustomsDeclaration, Transaction]:
    """Post a balanced ``BILAG`` reverse-charge import VAT voucher for a customs declaration.

    Enforces period locks, open financial year, and VAT registration status on
    ``declaration_date``. Uses ``2711`` / ``2700`` for deductible import VAT
    (codes 81 and 83), ``cost_account`` / ``2700`` for non-deductible import VAT
    (codes 82 and 84), and a memo basis pair carrying SAF-T ``TaxInformation`` so
    the MVA-melding picks up codes 81-85 accurately without inflating cost of goods.
    """
    decl = await get_declaration(db, company=company, declaration_id=declaration_id)
    if decl.status != "registrert":
        raise CustomsDeclarationStateError(
            f"tolldeklarasjon {decl.declaration_number} har status «{decl.status}» og kan "
            "ikke bokføres på nytt"
        )
    if not vatstatus.registered_on(company, decl.declaration_date):
        raise NotVatRegisteredError(
            f"selskapet var ikke mva-registrert {decl.declaration_date.isoformat()}, og kan "
            "ikke bokføre innførselsmva med kode 81-85"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, decl.declaration_date.year, on=decl.declaration_date
    )
    await period_locks.require_period_open(db, company=company, on=decl.declaration_date)

    accounts = await ledger_service._accounts_by_number(db, company)
    cost_account = _require_active_account(accounts, cost_account_number, "kostnadskonto")
    output_vat = _require_active_account(accounts, OUTPUT_VAT_ACCOUNT, "utgående mva-konto")

    tax_code = await ledger_service._resolve_tax_code(db, company, decl.mva_code)
    rate = posting.rate_on(tax_code, decl.declaration_date)
    vat_amount = posting.compute_tax(decl.customs_value_nok, rate)

    text = f"Innførselsmva deklarasjon {decl.declaration_number} ({decl.supplier_name})"[:255]
    basis_line = TransactionLine(
        record_id="1",
        account=cost_account,
        description=f"Tollgrunnlag kode {decl.mva_code}: {decl.declaration_number}"[:255],
        debit=decl.customs_value_nok,
        credit=ZERO,
    )
    posting.set_tax_information(
        basis_line,
        tax_code=tax_code,
        rate=rate,
        basis=decl.customs_value_nok,
        amount=vat_amount,
    )
    # Memo clearing credit on the same cost account so the foreign supplier
    # invoice's cost booking is not doubled in P&L.
    memo_clear_line = TransactionLine(
        record_id="2",
        account=cost_account,
        description=f"Motpost tollgrunnlag {decl.declaration_number}"[:255],
        debit=ZERO,
        credit=decl.customs_value_nok,
    )

    lines: list[TransactionLine] = [basis_line, memo_clear_line]
    next_rec = 3

    if vat_amount > ZERO:
        if decl.mva_code in DEDUCTIBLE_CUSTOMS_CODES:
            input_import_vat = await ensure_import_vat_account(db, company)
            lines.append(
                TransactionLine(
                    record_id=str(next_rec),
                    account=input_import_vat,
                    description=f"Fradrag innførselsmva kode {decl.mva_code}"[:255],
                    debit=vat_amount,
                    credit=ZERO,
                )
            )
            next_rec += 1
        else:
            lines.append(
                TransactionLine(
                    record_id=str(next_rec),
                    account=cost_account,
                    description=(f"Ikke fradragsberettiget innførselsmva kode {decl.mva_code}")[
                        :255
                    ],
                    debit=vat_amount,
                    credit=ZERO,
                )
            )
            next_rec += 1

        lines.append(
            TransactionLine(
                record_id=str(next_rec),
                account=output_vat,
                description=f"Beregnet innførselsmva kode {decl.mva_code}"[:255],
                debit=ZERO,
                credit=vat_amount,
            )
        )
        next_rec += 1

    if decl.freight_duty_nok > ZERO:
        contra_account = _require_active_account(accounts, contra_account_number, "motkonto")
        lines.append(
            TransactionLine(
                record_id=str(next_rec),
                account=cost_account,
                description=f"Toll og fraktavgift, deklarasjon {decl.declaration_number}"[:255],
                debit=decl.freight_duty_nok,
                credit=ZERO,
            )
        )
        next_rec += 1
        lines.append(
            TransactionLine(
                record_id=str(next_rec),
                account=contra_account,
                description=f"Skyldig toll/frakt, deklarasjon {decl.declaration_number}"[:255],
                debit=ZERO,
                credit=decl.freight_duty_nok,
            )
        )

    journal = await ensure_bilag_journal(db, company)
    tx_no = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=tx_no,
        financial_year=financial_year.year,
        period=decl.declaration_date.month,
        transaction_date=decl.declaration_date,
        gl_posting_date=decl.declaration_date,
        description=text,
        voucher_type=CUSTOMS_VOUCHER_TYPE,
        source_document_id=decl.declaration_number,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = lines
    posting.post(tx)
    db.add(tx)
    await db.flush()

    decl.vat_amount_nok = vat_amount
    decl.status = "bokfort"
    decl.transaction_pk = tx.id
    await db.flush()
    return decl, tx
