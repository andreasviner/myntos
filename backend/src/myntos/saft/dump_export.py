"""Portable full accounting dump export for Myntos (ZIP with PDFs, images, CSVs and JSON).

Unlike SAF-T Financial XML (:mod:`myntos.saft.export`) and the SAF-T-based
repatriation archive (:mod:`myntos.saft.repatriation`), a ``regnskap-dump`` v1.0
ZIP does not depend on Skatteetaten's SAF-T schema or 2025 year cutoff. It
exports every posted voucher across every financial year, every uploaded bilag
PDF and image, rendered invoice and credit-note PDFs, frozen EHF XMLs, extra
invoice attachments, payment reminders, bank statement files, incoming EHF and
emailed documents, payslip PDFs, statutory filing XMLs and receipts, company
logo, Norwegian Excel-friendly CSV reports, and machine-readable JSON files in
``data/`` alongside ``README.txt`` and ``manifest.json`` with SHA-256 checksums.

The format is shared with sister program **Kronel** (``source_program="kronel"``)
so companies can back up, restore into Myntos («Importer Myntos-dump»), or move
to Kronel («Flytt fra Myntos») with every bilag PDF and image attached directly
to its voucher. Every query filters strictly on ``company.id``
(docs/company-isolation.md).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer

from myntos import __version__
from myntos.aarsregnskap.models import AarsregnskapFiling
from myntos.aksjonaer.models import AksjonaerFiling
from myntos.amelding.models import AmeldingSubmission
from myntos.core.clock import OSLO as _OSLO
from myntos.core.clock import utc_now
from myntos.core.clock import zip_datetime as _zip_datetime
from myntos.core.formatting import filename_orgnr
from myntos.core.formatting import format_orgnr as _fmt_orgnr
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.bank.models import BankRule, BankStatement, BankStatementFile
from myntos.domain.bank.payment_models import OcrImportFile
from myntos.domain.bilag.models import Attachment, VoucherExplanation
from myntos.domain.bilag.service import sanitise_filename
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura.models import (
    DEFAULT_DOCUMENT_NUMBER_FORMAT,
    DocumentSeries,
    DocumentType,
    DocumentYearSeries,
    InvoiceReminder,
    InvoiceStatus,
    SalesDocument,
)
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    DimensionType,
    FinancialYear,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.lonn.models import Employee, PayrollRun, PayrollRunStatus
from myntos.domain.mottak.models import IncomingMailDocument
from myntos.domain.mva.models import MvaFiling
from myntos.domain.peppol.models import PeppolIncomingDocument
from myntos.domain.produkter.models import Product
from myntos.saft.archive import safe_relative_path as _safe_relative_path
from myntos.saft.archive import unique_arcname as _unique_arcname
from myntos.saft.models import ImportedDocument
from myntos.skattemelding.models import SkattemeldingAttachment, SkattemeldingFiling
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

DUMP_FORMAT = "regnskap-dump"
DUMP_FORMAT_VERSION = "1.0"
ZERO = Decimal("0.00")

_SPOOL_MAX_MEMORY = 16 * 1024 * 1024

_ACCOUNT_TYPE_TO_PORTABLE: dict[AccountType, str] = {
    AccountType.EIENDEL: "asset",
    AccountType.GJELD: "liability",
    AccountType.EGENKAPITAL: "equity",
    AccountType.INNTEKT: "income",
    AccountType.KOSTNAD: "expense",
}

_PARTY_TYPE_TO_PORTABLE: dict[PartyType, str] = {
    PartyType.KUNDE: "customer",
    PartyType.LEVERANDOR: "supplier",
}

_EXT_FOR_MIME: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "application/pdf": ".pdf",
}


@dataclass
class RegnskapDump:
    """A built portable regnskap dump ZIP ready to stream to the caller."""

    filename: str
    spool: tempfile.SpooledTemporaryFile[bytes]
    file_count: int


def dump_filename(
    orgnr: str | None,
    exported_at: datetime,
    *,
    year: int | None = None,
    company_id: int | None = None,
) -> str:
    """``myntos-dump-<orgnr>-<yyyymmdd>.zip`` (or with ``-<year>``) in Oslo time."""
    stamp = exported_at.astimezone(_OSLO).strftime("%Y%m%d")
    slug = filename_orgnr(orgnr, company_id=company_id)
    if year is not None:
        return f"myntos-dump-{slug}-{year}-{stamp}.zip"
    return f"myntos-dump-{slug}-{stamp}.zip"


def _fmt_nok_csv(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",")


def _fmt_date_no(value: date | None) -> str:
    if value is None:
        return ""
    return value.strftime("%d.%m.%Y")


def _dec_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{value:.2f}"


def _rate_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.normalize(), "f")


def _csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    stripped = text.lstrip(" \t\r\n")
    if (text and text[0] in ("=", "+", "-", "@", "\t", "\r")) or (
        stripped and stripped[0] in ("=", "+", "-", "@")
    ):
        return "'" + text
    return text


def _build_csv(headers: list[str], rows: list[list[Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([_csv_cell(cell) for cell in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _dimension_kind(code: str, description: str) -> str:
    low = f"{code} {description}".lower()
    if "prosjekt" in low or "project" in low:
        return "prosjekt"
    if "driftsgren" in low:
        return "driftsgren"
    if "produkt" in low or "product" in low:
        return "produkt"
    return "avdeling"


async def _load_or_missing(
    storage: DocumentStorage, storage_key: str, *, label: str
) -> tuple[bytes | None, str | None]:
    try:
        return await storage.load(storage_key), None
    except ObjectNotFoundError:
        logger.exception("Missing document storage object during regnskap dump: %s", label)
        note = (
            f"Kunne ikke hente filen fra dokumentlageret ({label}).\n"
            "Ta kontakt med kontakt@myntos.no dersom du trenger bistand.\n"
        )
        return None, note


async def build_regnskap_dump(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    year: int | None = None,
    exported_at: datetime | None = None,
) -> RegnskapDump:
    """Assemble a complete portable ``regnskap-dump`` v1.0 ZIP for ``company``.

    Every database query filters explicitly on ``company.id`` so another
    company's vouchers, attachments, invoices, bank statements, filings, or
    imported documents can never enter the archive.
    """
    moment = exported_at or utc_now()
    zip_time = _zip_datetime(moment)
    spool: tempfile.SpooledTemporaryFile[bytes] = tempfile.SpooledTemporaryFile(  # noqa: SIM115
        max_size=_SPOOL_MAX_MEMORY
    )
    used_names: set[str] = set()
    files_meta: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []

    try:
        with zipfile.ZipFile(spool, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:

            def add_bytes(arcname: str, data: bytes) -> str:
                unique = _unique_arcname(used_names, arcname)
                info = zipfile.ZipInfo(filename=unique, date_time=zip_time)
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, data)
                files_meta[unique] = {
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "bytes": len(data),
                }
                return unique

            def add_json(arcname: str, payload: Any) -> str:
                raw = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
                return add_bytes(arcname, raw)

            # 1. Accounts (with latest grouping & opening balances)
            accounts = list(
                await db.scalars(
                    select(Account)
                    .options(
                        selectinload(Account.groupings),
                        selectinload(Account.opening_balances),
                    )
                    .where(Account.company_id == company.id)
                    .order_by(Account.account_number)
                )
            )
            accounts_json: list[dict[str, Any]] = []
            for acc in accounts:
                latest_group = (
                    max(acc.groupings, key=lambda g: g.financial_year) if acc.groupings else None
                )
                obs: dict[str, str] = {}
                for ob in acc.opening_balances:
                    if year is not None and ob.financial_year != year:
                        continue
                    net_ob = ob.opening_debit - ob.opening_credit
                    if net_ob != ZERO:
                        obs[str(ob.financial_year)] = f"{net_ob:.2f}"
                accounts_json.append(
                    {
                        "number": acc.account_number,
                        "name": acc.description,
                        "account_type": _ACCOUNT_TYPE_TO_PORTABLE.get(acc.account_type, "expense"),
                        "default_vat_code": None,
                        "grouping_category": (
                            latest_group.grouping_category if latest_group else "NA"
                        ),
                        "grouping_code": latest_group.grouping_code if latest_group else "NA",
                        "is_active": acc.is_active,
                        "is_bank_account": acc.is_bank_account
                        or acc.account_number in {"1900", "1920"},
                        "opening_balances": obs,
                    }
                )
            add_json("data/kontoplan.json", accounts_json)
            add_bytes(
                "rapporter/kontoplan.csv",
                _build_csv(
                    ["Konto", "Kontonavn", "Type", "Gruppering", "Aktiv"],
                    [
                        [
                            a["number"],
                            a["name"],
                            a["account_type"],
                            f"{a['grouping_category']}/{a['grouping_code']}",
                            "Ja" if a["is_active"] else "Nei",
                        ]
                        for a in accounts_json
                    ],
                ),
            )

            # 2. Dimensions
            dim_types = list(
                await db.scalars(
                    select(DimensionType)
                    .options(selectinload(DimensionType.values))
                    .where(DimensionType.company_id == company.id)
                    .order_by(DimensionType.code)
                )
            )
            dimensions_json: list[dict[str, Any]] = []
            for dt in dim_types:
                kind = _dimension_kind(dt.code, dt.description)
                for val in sorted(dt.values, key=lambda v: v.value):
                    dimensions_json.append(
                        {
                            "kind": kind,
                            "type_code": dt.code,
                            "type_name": dt.description,
                            "code": val.value,
                            "name": val.description,
                            "is_active": dt.is_active and val.is_active,
                        }
                    )
            add_json("data/dimensjoner.json", dimensions_json)

            # 3. Parties (customers & suppliers)
            parties = list(
                await db.scalars(
                    select(Party)
                    .options(
                        selectinload(Party.balance_account),
                        selectinload(Party.opening_balances),
                    )
                    .where(Party.company_id == company.id)
                    .order_by(Party.party_type, Party.party_id, Party.id)
                )
            )
            party_key_by_id: dict[int, str] = {}
            parties_json: list[dict[str, Any]] = []
            customer_rows: list[list[Any]] = []
            supplier_rows: list[list[Any]] = []
            for party in parties:
                portable_type = _PARTY_TYPE_TO_PORTABLE.get(party.party_type, "customer")
                pkey = f"{portable_type}:{party.party_id}"
                party_key_by_id[party.id] = pkey
                p_obs: dict[str, str] = {}
                for pob in party.opening_balances:
                    if year is not None and pob.financial_year != year:
                        continue
                    net_pob = pob.opening_debit - pob.opening_credit
                    if net_pob != ZERO:
                        p_obs[str(pob.financial_year)] = f"{net_pob:.2f}"
                parties_json.append(
                    {
                        "party_key": pkey,
                        "party_type": portable_type,
                        "party_number": party.party_id,
                        "name": party.name,
                        "orgnr": party.orgnr or "",
                        "address": party.address_line or "",
                        "postal_code": party.postal_code or "",
                        "city": party.city or "",
                        "country": party.country or "NO",
                        "email": "",
                        "phone": "",
                        "bank_account": "",
                        "iban": "",
                        "bic": "",
                        "invoice_language": party.invoice_language or "nb",
                        "peppol_endpoint": "",
                        "payment_terms_days": 14,
                        "notes": "",
                        "balance_account": (
                            party.balance_account.account_number if party.balance_account else None
                        ),
                        "opening_balances": p_obs,
                        "is_active": True,
                    }
                )
                row = [
                    party.party_id,
                    party.name,
                    party.orgnr or "",
                    party.address_line or "",
                    party.postal_code or "",
                    party.city or "",
                    party.country or "NO",
                ]
                if portable_type == "customer":
                    customer_rows.append(row)
                else:
                    supplier_rows.append(row)
            add_json("data/parter.json", parties_json)
            party_csv_headers = [
                "Nummer",
                "Navn",
                "Org.nr.",
                "Adresse",
                "Postnr.",
                "Poststed",
                "Land",
            ]
            add_bytes("rapporter/kunder.csv", _build_csv(party_csv_headers, customer_rows))
            add_bytes("rapporter/leverandorer.csv", _build_csv(party_csv_headers, supplier_rows))

            # 4. Products
            products = list(
                await db.scalars(
                    select(Product)
                    .where(Product.company_id == company.id)
                    .order_by(Product.product_number, Product.id)
                )
            )
            products_json = [
                {
                    "code": prod.product_number,
                    "name": prod.name,
                    "description": prod.description or "",
                    "unit": prod.unit,
                    "unit_price": _dec_str(prod.unit_price),
                    "cost_price": _dec_str(prod.cost_price),
                    "sales_account": prod.sales_account_number,
                    "vat_code": prod.tax_code,
                    "is_active": prod.active,
                }
                for prod in products
            ]
            add_json("data/produkter.json", products_json)
            add_bytes(
                "rapporter/produkter.csv",
                _build_csv(
                    [
                        "Produktnummer",
                        "Navn",
                        "Beskrivelse",
                        "Enhet",
                        "Pris eks. mva",
                        "Innkjøpspris",
                        "Salgskonto",
                        "MVA-kode",
                        "Aktiv",
                    ],
                    [
                        [
                            p.product_number,
                            p.name,
                            p.description or "",
                            p.unit,
                            _fmt_nok_csv(p.unit_price),
                            _fmt_nok_csv(p.cost_price) if p.cost_price is not None else "",
                            p.sales_account_number,
                            p.tax_code,
                            "Ja" if p.active else "Nei",
                        ]
                        for p in products
                    ],
                ),
            )

            # 5. Posted vouchers (all journals), attachments (PDFs/images), and explanations
            tx_query = (
                select(Transaction)
                .join(Journal, Journal.id == Transaction.journal_id)
                .options(
                    selectinload(Transaction.journal),
                    selectinload(Transaction.lines).selectinload(TransactionLine.account),
                    selectinload(Transaction.lines).selectinload(TransactionLine.party),
                    selectinload(Transaction.lines).selectinload(TransactionLine.tax_code),
                    selectinload(Transaction.lines)
                    .selectinload(TransactionLine.analysis)
                    .selectinload(TransactionLineAnalysis.dimension_value),
                )
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                )
            )
            if year is not None:
                tx_query = tx_query.where(Transaction.financial_year == year)
            transactions = list(
                await db.scalars(
                    tx_query.order_by(
                        Transaction.financial_year,
                        Transaction.gl_posting_date,
                        Transaction.id,
                    )
                )
            )

            dim_type_by_id: dict[int, DimensionType] = {dt.id: dt for dt in dim_types}

            # Load bilag attachments & explanations scoped to company_id
            att_rows = list(
                await db.scalars(
                    select(Attachment)
                    .where(Attachment.company_id == company.id)
                    .order_by(Attachment.transaction_pk, Attachment.id)
                )
            )
            atts_by_tx: dict[int, list[Attachment]] = {}
            for att in att_rows:
                atts_by_tx.setdefault(att.transaction_pk, []).append(att)

            expl_rows = list(
                await db.scalars(
                    select(VoucherExplanation)
                    .where(VoucherExplanation.company_id == company.id)
                    .order_by(VoucherExplanation.transaction_pk, VoucherExplanation.id)
                )
            )
            expl_by_tx: dict[int, str] = {e.transaction_pk: e.text for e in expl_rows}

            reversed_pks: set[int] = {
                tx.reverses_transaction_pk
                for tx in transactions
                if tx.reverses_transaction_pk is not None
            }

            # Build unique voucher_key per transaction
            tx_key_by_pk: dict[int, str] = {}
            used_vkeys: set[str] = set()
            for tx in transactions:
                j_code = tx.journal.journal_id
                base_key = f"{j_code}-{tx.transaction_id}"
                candidate = base_key
                n = 2
                while candidate in used_vkeys:
                    candidate = f"{base_key}-{n}"
                    n += 1
                used_vkeys.add(candidate)
                tx_key_by_pk[tx.id] = candidate

            vouchers_json: list[dict[str, Any]] = []
            explanation_lines: list[str] = []
            total_lines = 0
            attachments_exported = 0
            vouchers_by_year: dict[int, list[Transaction]] = {}

            for tx in transactions:
                vouchers_by_year.setdefault(tx.financial_year, []).append(tx)
                vkey = tx_key_by_pk[tx.id]
                expl_text = expl_by_tx.get(tx.id)
                if expl_text:
                    explanation_lines.append(
                        f"[{tx.financial_year}] Bilag {tx.transaction_id} "
                        f"({tx.journal.journal_id}):"
                    )
                    explanation_lines.append(expl_text.strip())
                    explanation_lines.append("")

                att_list: list[dict[str, Any]] = []
                for seq, att in enumerate(atts_by_tx.get(tx.id, []), start=1):
                    safe_voucher = sanitise_filename(vkey)
                    safe_name = sanitise_filename(att.filename, content_type=att.content_type)
                    target = f"bilag/{tx.financial_year}/{safe_voucher}_{seq:02d}_{safe_name}"
                    content, missing_note = await _load_or_missing(
                        storage,
                        att.storage_key,
                        label=f"bilag {vkey} (id {att.id})",
                    )
                    if content is not None:
                        stored_arc = add_bytes(target, content)
                        attachments_exported += 1
                        att_list.append(
                            {
                                "archive_path": stored_arc,
                                "filename": att.filename,
                                "content_type": att.content_type,
                                "byte_size": len(content),
                                "sha256": hashlib.sha256(content).hexdigest(),
                            }
                        )
                    elif missing_note is not None:
                        add_bytes(f"{target}.mangler.txt", missing_note.encode("utf-8"))
                        warnings.append(f"Mangler bilagsfil for {vkey} (id {att.id}).")

                lines_json: list[dict[str, Any]] = []
                sorted_lines = sorted(tx.lines, key=lambda item: (item.id, item.record_id))
                for line_no, ln in enumerate(sorted_lines, start=1):
                    total_lines += 1
                    dims: list[dict[str, str]] = []
                    for anal in ln.analysis:
                        dv = anal.dimension_value
                        dim_t = dim_type_by_id.get(dv.dimension_type_id)
                        dkind = (
                            _dimension_kind(dim_t.code, dim_t.description) if dim_t else "avdeling"
                        )
                        dims.append(
                            {
                                "kind": dkind,
                                "code": dv.value,
                                "name": dv.description,
                            }
                        )

                    std_vat = ln.tax_code.standard_tax_code if ln.tax_code is not None else None
                    vat_rate_pct: Decimal | None = (
                        (ln.tax_rate * Decimal("100")).quantize(Decimal("0.01"))
                        if ln.tax_rate is not None
                        else None
                    )
                    vat_amt: Decimal | None = None
                    if ln.debit_tax_amount and ln.debit_tax_amount > ZERO:
                        vat_amt = ln.debit_tax_amount
                    elif ln.credit_tax_amount and ln.credit_tax_amount > ZERO:
                        vat_amt = ln.credit_tax_amount
                    elif std_vat is not None:
                        vat_amt = ZERO

                    is_vat_line = ln.tax_code_id is None and ln.account.account_number.startswith(
                        ("270", "271")
                    )
                    party_portable_type = (
                        _PARTY_TYPE_TO_PORTABLE.get(ln.party.party_type, "customer")
                        if ln.party is not None
                        else None
                    )
                    lines_json.append(
                        {
                            "line_number": line_no,
                            "account_number": ln.account.account_number,
                            "account_name": ln.account.description,
                            "party_key": party_key_by_id.get(ln.party_id) if ln.party_id else None,
                            "party_number": ln.party.party_id if ln.party else None,
                            "party_type": party_portable_type,
                            "party_name": ln.party.name if ln.party else None,
                            "description": ln.description,
                            "debit": _dec_str(ln.debit),
                            "credit": _dec_str(ln.credit),
                            "vat_code": std_vat,
                            "vat_rate": _rate_str(vat_rate_pct),
                            "vat_basis": _dec_str(ln.tax_base),
                            "vat_amount": _dec_str(vat_amt),
                            "vat_debit": _dec_str(ln.debit_tax_amount),
                            "vat_credit": _dec_str(ln.credit_tax_amount),
                            "vat_specification": ln.vat_specification,
                            "is_vat_line": is_vat_line,
                            "currency_code": ln.currency_code or "NOK",
                            "currency_amount": _dec_str(ln.currency_amount),
                            "exchange_rate": _rate_str(ln.exchange_rate),
                            "dimensions": dims,
                            "quantity": None,
                            "quantity_unit": None,
                        }
                    )

                vouchers_json.append(
                    {
                        "voucher_key": vkey,
                        "fiscal_year": tx.financial_year,
                        "voucher_number": tx.transaction_id,
                        "journal_code": tx.journal.journal_id,
                        "voucher_date": tx.transaction_date.isoformat(),
                        "posting_date": tx.gl_posting_date.isoformat(),
                        "description": tx.description,
                        "reference": tx.source_document_id or "",
                        "source_document_id": tx.source_document_id,
                        "voucher_type": tx.voucher_type,
                        "explanation": expl_text,
                        "reverses_voucher_key": (
                            tx_key_by_pk.get(tx.reverses_transaction_pk)
                            if tx.reverses_transaction_pk
                            else None
                        ),
                        "is_reversed": tx.id in reversed_pks,
                        "lines": lines_json,
                        "attachments": att_list,
                    }
                )

            add_json("data/bilag.json", vouchers_json)
            if explanation_lines:
                heading = (
                    "Begrunnelser for manuelle bilag og korrigeringer "
                    "(bokføringsforskriften § 5-12)"
                )
                add_bytes(
                    "bilag/begrunnelser.txt",
                    "\n".join([heading, "=" * len(heading), "", *explanation_lines]).encode(
                        "utf-8"
                    ),
                )

            # Financial years & per-year human-readable CSV reports
            fy_rows = list(
                await db.scalars(
                    select(FinancialYear)
                    .where(FinancialYear.company_id == company.id)
                    .order_by(FinancialYear.year)
                )
            )
            fy_by_year = {fy.year: fy for fy in fy_rows}
            years_set = set(vouchers_by_year.keys())
            if year is not None:
                years_set.add(year)
            elif not years_set and fy_rows:
                years_set.update(fy.year for fy in fy_rows)
            fiscal_years = sorted(years_set)

            # Opening balances per account per year for Saldobalanse CSV
            ob_by_year_acc: dict[tuple[int, str], Decimal] = {}
            for acc in accounts:
                for ob in acc.opening_balances:
                    ob_by_year_acc[(ob.financial_year, acc.account_number)] = (
                        ob.opening_debit - ob.opening_credit
                    )

            for fy in fiscal_years:
                fy_txs = vouchers_by_year.get(fy, [])
                acc_totals: dict[str, list[Decimal]] = {}
                acc_meta: dict[str, tuple[str, str]] = {
                    a["number"]: (a["name"], a["account_type"]) for a in accounts_json
                }
                for a in accounts_json:
                    ib_val = ob_by_year_acc.get((fy, a["number"]), ZERO)
                    if ib_val != ZERO:
                        acc_totals[a["number"]] = [ib_val, ZERO, ZERO]

                journal_rows: list[list[Any]] = []
                hovedbok_rows: list[list[Any]] = []
                for tx in fy_txs:
                    is_ib = tx.journal.journal_id == "IB"
                    for ln in sorted(tx.lines, key=lambda item: (item.id, item.record_id)):
                        anum = ln.account.account_number
                        if anum not in acc_totals:
                            acc_totals[anum] = [ZERO, ZERO, ZERO]
                        if is_ib:
                            if ob_by_year_acc.get((fy, anum), ZERO) == ZERO:
                                acc_totals[anum][0] += ln.debit - ln.credit
                        else:
                            acc_totals[anum][1] += ln.debit
                            acc_totals[anum][2] += ln.credit
                        vat_s = ln.tax_code.standard_tax_code if ln.tax_code else ""
                        party_s = ln.party.name if ln.party else ""
                        journal_rows.append(
                            [
                                tx.transaction_id,
                                _fmt_date_no(tx.gl_posting_date),
                                tx.journal.journal_id,
                                anum,
                                ln.account.description,
                                party_s,
                                vat_s,
                                ln.description or tx.description,
                                _fmt_nok_csv(ln.debit),
                                _fmt_nok_csv(ln.credit),
                            ]
                        )
                        hovedbok_rows.append(
                            [
                                anum,
                                ln.account.description,
                                _fmt_date_no(tx.gl_posting_date),
                                tx.transaction_id,
                                tx.journal.journal_id,
                                party_s,
                                vat_s,
                                ln.description or tx.description,
                                _fmt_nok_csv(ln.debit),
                                _fmt_nok_csv(ln.credit),
                            ]
                        )

                sb_rows: list[list[Any]] = []
                for anum in sorted(acc_totals):
                    ib_v, p_deb, p_cred = acc_totals[anum]
                    ub_v = ib_v + p_deb - p_cred
                    aname, atype = acc_meta.get(anum, (f"Konto {anum}", "expense"))
                    sb_rows.append(
                        [
                            anum,
                            aname,
                            atype,
                            _fmt_nok_csv(ib_v),
                            _fmt_nok_csv(p_deb),
                            _fmt_nok_csv(p_cred),
                            _fmt_nok_csv(ub_v),
                        ]
                    )
                add_bytes(
                    f"rapporter/{fy}/saldobalanse_{fy}.csv",
                    _build_csv(
                        [
                            "Konto",
                            "Kontonavn",
                            "Type",
                            "IB",
                            "Periode Debet",
                            "Periode Kredit",
                            "UB",
                        ],
                        sb_rows,
                    ),
                )
                add_bytes(
                    f"rapporter/{fy}/bilagsjournal_{fy}.csv",
                    _build_csv(
                        [
                            "Bilagsnummer",
                            "Dato",
                            "Journal",
                            "Konto",
                            "Kontonavn",
                            "Part",
                            "MVA-kode",
                            "Beskrivelse",
                            "Debet",
                            "Kredit",
                        ],
                        journal_rows,
                    ),
                )
                hovedbok_rows.sort(key=lambda r: (str(r[0]), str(r[3])))
                add_bytes(
                    f"rapporter/{fy}/hovedbok_{fy}.csv",
                    _build_csv(
                        [
                            "Konto",
                            "Kontonavn",
                            "Dato",
                            "Bilagsnummer",
                            "Journal",
                            "Part",
                            "MVA-kode",
                            "Beskrivelse",
                            "Debet",
                            "Kredit",
                        ],
                        hovedbok_rows,
                    ),
                )

            # 6. Sales invoices & credit notes (PDFs, EHF XML, extra attachments, reminders)
            invoices = list(
                await db.scalars(
                    select(SalesDocument)
                    .options(selectinload(SalesDocument.lines), undefer(SalesDocument.ehf_xml))
                    .where(
                        SalesDocument.company_id == company.id,
                        SalesDocument.status == InvoiceStatus.UTSTEDT,
                    )
                    .order_by(SalesDocument.issue_date, SalesDocument.id)
                )
            )
            if year is not None:
                invoices = [
                    inv for inv in invoices if inv.issue_date and inv.issue_date.year == year
                ]
            extra_atts = list(
                await db.scalars(
                    select(InvoiceExtraAttachment)
                    .where(InvoiceExtraAttachment.company_id == company.id)
                    .order_by(InvoiceExtraAttachment.sales_document_id, InvoiceExtraAttachment.id)
                )
            )
            extra_by_doc: dict[int, list[InvoiceExtraAttachment]] = {}
            for ea in extra_atts:
                extra_by_doc.setdefault(ea.sales_document_id, []).append(ea)

            reminders = list(
                await db.scalars(
                    select(InvoiceReminder)
                    .where(InvoiceReminder.company_id == company.id)
                    .order_by(InvoiceReminder.sales_document_id, InvoiceReminder.sequence_no)
                )
            )
            rem_by_doc: dict[int, list[InvoiceReminder]] = {}
            for rem in reminders:
                rem_by_doc.setdefault(rem.sales_document_id, []).append(rem)

            invoices_json: list[dict[str, Any]] = []
            invoice_csv_rows: list[list[Any]] = []
            for doc in invoices:
                kind = "kreditnota" if doc.document_type is DocumentType.KREDITNOTA else "faktura"
                doc_year = doc.issue_date.year if doc.issue_date else moment.year
                num = sanitise_filename(doc.document_number or str(doc.id))
                pdf_bytes = faktura_pdf.render(doc)
                pdf_arc = add_bytes(f"fakturaer/{doc_year}/{kind}-{num}.pdf", pdf_bytes)
                ehf_arc: str | None = None
                if doc.ehf_xml:
                    ehf_arc = add_bytes(
                        f"fakturaer/{doc_year}/{kind}-{num}.ehf.xml",
                        doc.ehf_xml.encode("utf-8"),
                    )

                extra_paths: list[str] = []
                for ea in extra_by_doc.get(doc.id, []):
                    safe_ea = sanitise_filename(ea.filename, content_type=ea.content_type)
                    ea_target = f"fakturaer/vedlegg/{kind}-{num}_id{ea.id}_{safe_ea}"
                    ea_content, ea_missing = await _load_or_missing(
                        storage, ea.storage_key, label=f"fakturavedlegg id {ea.id}"
                    )
                    if ea_content is not None:
                        extra_paths.append(add_bytes(ea_target, ea_content))
                    elif ea_missing is not None:
                        add_bytes(f"{ea_target}.mangler.txt", ea_missing.encode("utf-8"))
                        warnings.append(f"Mangler fakturavedlegg id {ea.id}.")

                rem_paths: list[str] = []
                for rem in rem_by_doc.get(doc.id, []):
                    r_target = (
                        f"fakturaer/purringer/faktura-{num}-{rem.kind.value}-{rem.sequence_no}.pdf"
                    )
                    r_content, r_missing = await _load_or_missing(
                        storage, rem.pdf_storage_key, label=f"purring id {rem.id}"
                    )
                    if r_content is not None:
                        rem_paths.append(add_bytes(r_target, r_content))
                    elif r_missing is not None:
                        add_bytes(f"{r_target}.mangler.txt", r_missing.encode("utf-8"))
                        warnings.append(f"Mangler purrings-PDF id {rem.id}.")

                subtotal_net = sum((ln.net_amount for ln in doc.lines), ZERO)
                total_vat = sum((ln.vat_amount for ln in doc.lines), ZERO)
                total_gross = subtotal_net + total_vat
                invoices_json.append(
                    {
                        "document_type": kind,
                        "invoice_number": doc.document_number,
                        "status": doc.status.value,
                        "issue_date": doc.issue_date.isoformat() if doc.issue_date else None,
                        "due_date": doc.due_date.isoformat() if doc.due_date else None,
                        "delivery_date": (
                            doc.delivery_date.isoformat() if doc.delivery_date else None
                        ),
                        "customer_key": (
                            party_key_by_id.get(doc.party_id) if doc.party_id else None
                        ),
                        "customer_name": doc.buyer_name,
                        "customer_orgnr": doc.buyer_orgnr or "",
                        "currency_code": doc.currency_code,
                        "exchange_rate": _rate_str(doc.exchange_rate),
                        "kid": doc.payment_reference or "",
                        "your_ref": doc.buyer_reference or "",
                        "order_ref": doc.order_reference or "",
                        "subtotal_net": _dec_str(subtotal_net),
                        "total_vat": _dec_str(total_vat),
                        "total_gross": _dec_str(total_gross),
                        "voucher_key": (
                            tx_key_by_pk.get(doc.transaction_pk) if doc.transaction_pk else None
                        ),
                        "pdf_path": pdf_arc,
                        "ehf_xml_path": ehf_arc,
                        "extra_attachments": extra_paths,
                        "reminders": rem_paths,
                        "lines": [
                            {
                                "line_number": ln.line_no,
                                "description": ln.description,
                                "quantity": _rate_str(ln.quantity),
                                "unit": ln.unit_code,
                                "unit_price": _dec_str(ln.unit_price),
                                "discount_pct": _rate_str(ln.discount_rate * Decimal("100")),
                                "account_number": ln.income_account_number,
                                "vat_code": ln.tax_code,
                                "vat_rate": _rate_str(ln.tax_rate * Decimal("100")),
                                "net_amount": _dec_str(ln.net_amount),
                                "vat_amount": _dec_str(ln.vat_amount),
                                "gross_amount": _dec_str(ln.gross_amount),
                            }
                            for ln in doc.lines
                        ],
                    }
                )
                invoice_csv_rows.append(
                    [
                        kind,
                        doc.document_number or "",
                        doc.status.value,
                        _fmt_date_no(doc.issue_date),
                        _fmt_date_no(doc.due_date),
                        doc.buyer_name,
                        doc.currency_code,
                        _fmt_nok_csv(subtotal_net),
                        _fmt_nok_csv(total_vat),
                        _fmt_nok_csv(total_gross),
                        doc.payment_reference or "",
                    ]
                )
            add_json("data/fakturaer.json", invoices_json)
            add_bytes(
                "rapporter/fakturaer.csv",
                _build_csv(
                    [
                        "Type",
                        "Fakturanummer",
                        "Status",
                        "Fakturadato",
                        "Forfallsdato",
                        "Kunde",
                        "Valuta",
                        "Netto",
                        "MVA",
                        "Brutto",
                        "KID",
                    ],
                    invoice_csv_rows,
                ),
            )

            # 7. Supplier invoices
            si_rows = list(
                await db.scalars(
                    select(SupplierInvoice)
                    .options(selectinload(SupplierInvoice.party))
                    .where(SupplierInvoice.company_id == company.id)
                    .order_by(SupplierInvoice.invoice_date, SupplierInvoice.id)
                )
            )
            if year is not None:
                si_rows = [si for si in si_rows if si.invoice_date.year == year]
            si_json = [
                {
                    "supplier_key": party_key_by_id.get(si.party_id),
                    "supplier_name": si.party.name if si.party else "",
                    "supplier_orgnr": (si.party.orgnr or "") if si.party else "",
                    "invoice_number": si.invoice_number,
                    "invoice_date": si.invoice_date.isoformat(),
                    "due_date": si.due_date.isoformat(),
                    "description": si.description,
                    "currency_code": si.currency,
                    "exchange_rate": _rate_str(si.exchange_rate),
                    "net_amount": _dec_str(si.nok_net_total),
                    "vat_amount": _dec_str(si.nok_vat_total),
                    "gross_amount": _dec_str(si.gross_amount),
                    "nok_gross_amount": _dec_str(si.nok_gross_total),
                    "is_credit_note": si.is_credit_note,
                    "kid": si.payment_reference or "",
                    "voucher_key": tx_key_by_pk.get(si.transaction_pk),
                }
                for si in si_rows
            ]
            add_json("data/leverandorfakturaer.json", si_json)
            add_bytes(
                "rapporter/leverandorfakturaer.csv",
                _build_csv(
                    [
                        "Leverandør",
                        "Fakturanummer",
                        "Dato",
                        "Forfall",
                        "Beskrivelse",
                        "Valuta",
                        "Netto NOK",
                        "MVA NOK",
                        "Brutto NOK",
                    ],
                    [
                        [
                            si.party.name if si.party else "",
                            si.invoice_number,
                            _fmt_date_no(si.invoice_date),
                            _fmt_date_no(si.due_date),
                            si.description,
                            si.currency,
                            _fmt_nok_csv(si.nok_net_total),
                            _fmt_nok_csv(si.nok_vat_total),
                            _fmt_nok_csv(si.nok_gross_total),
                        ]
                        for si in si_rows
                    ],
                ),
            )

            # 8. Fixed assets
            assets = list(
                await db.scalars(
                    select(FixedAsset)
                    .where(FixedAsset.company_id == company.id)
                    .order_by(FixedAsset.acquired_on, FixedAsset.id)
                )
            )
            assets_json = [
                {
                    "name": fa.description,
                    "asset_account": fa.account_number,
                    "depreciation_account": "6010",
                    "saldo_group": fa.saldogruppe,
                    "acquisition_date": fa.acquired_on.isoformat(),
                    "acquisition_cost": _dec_str(fa.cost),
                    "investment_grant": _dec_str(fa.grant),
                    "opening_year": fa.opening_year,
                    "opening_value": _dec_str(fa.opening_value),
                    "disposed_date": fa.disposed_on.isoformat() if fa.disposed_on else None,
                    "disposal_proceeds": _dec_str(fa.disposal_proceeds),
                    "notes": fa.note or "",
                }
                for fa in assets
            ]
            add_json("data/anlegg.json", assets_json)

            # 9. Bank accounts, statements, camt.053 & OCR files, and rules
            bank_accounts_json = [
                {
                    "label": ba.label or "Bankkonto",
                    "account_number": ba.account,
                    "iban": ba.iban or "",
                    "bic": ba.bic or "",
                    "gl_account_number": ba.effective_ledger_account,
                    "currency_code": ba.currency,
                    "is_primary": ba.is_primary,
                    "is_credit_line": False,
                }
                for ba in company.bank_accounts
            ]
            bank_files = list(
                await db.scalars(
                    select(BankStatementFile)
                    .where(BankStatementFile.company_id == company.id)
                    .order_by(BankStatementFile.id)
                )
            )
            bank_file_entries: list[dict[str, Any]] = []
            for bf in bank_files:
                safe_bf = sanitise_filename(bf.filename)
                target = f"bank/id{bf.id}_{safe_bf}"
                bf_bytes, bf_missing = await _load_or_missing(
                    storage, bf.storage_key, label=f"kontoutskrift id {bf.id}"
                )
                arc_p: str | None = None
                if bf_bytes is not None:
                    arc_p = add_bytes(target, bf_bytes)
                elif bf_missing is not None:
                    add_bytes(f"{target}.mangler.txt", bf_missing.encode("utf-8"))
                    warnings.append(f"Mangler kontoutskrift id {bf.id}.")
                bank_file_entries.append({"filename": bf.filename, "archive_path": arc_p})

            ocr_files = list(
                await db.scalars(
                    select(OcrImportFile)
                    .where(OcrImportFile.company_id == company.id)
                    .order_by(OcrImportFile.id)
                )
            )
            for ocr_f in ocr_files:
                safe_ocr = sanitise_filename(ocr_f.filename)
                target = f"bank/ocr_id{ocr_f.id}_{safe_ocr}"
                ocr_bytes, ocr_missing = await _load_or_missing(
                    storage, ocr_f.storage_key, label=f"OCR-fil id {ocr_f.id}"
                )
                if ocr_bytes is not None:
                    add_bytes(target, ocr_bytes)
                elif ocr_missing is not None:
                    add_bytes(f"{target}.mangler.txt", ocr_missing.encode("utf-8"))
                    warnings.append(f"Mangler OCR-fil id {ocr_f.id}.")

            bank_rules = list(
                await db.scalars(
                    select(BankRule)
                    .where(BankRule.company_id == company.id)
                    .order_by(BankRule.priority, BankRule.id)
                )
            )
            bank_stmts = list(
                await db.scalars(
                    select(BankStatement)
                    .options(selectinload(BankStatement.bank_account))
                    .where(BankStatement.company_id == company.id)
                    .order_by(BankStatement.id)
                )
            )
            add_json(
                "data/bank.json",
                {
                    "bank_accounts": bank_accounts_json,
                    "files": bank_file_entries,
                    "bank_rules": [
                        {
                            "name": r.name,
                            "direction": r.direction,
                            "match_text": r.match_text or r.match_counterparty or "",
                        }
                        for r in bank_rules
                    ],
                    "statements": [
                        {
                            "statement_id": st.statement_ref,
                            "currency_code": (
                                st.bank_account.currency if st.bank_account else "NOK"
                            ),
                            "from_date": st.from_date.isoformat() if st.from_date else None,
                            "to_date": st.to_date.isoformat() if st.to_date else None,
                            "opening_balance": _dec_str(st.opening_balance),
                            "closing_balance": _dec_str(st.closing_balance),
                        }
                        for st in bank_stmts
                    ],
                },
            )

            # 10. Incoming documents (Peppol EHF + emailed bilag)
            incoming_json: list[dict[str, Any]] = []
            incoming_ehf = list(
                await db.scalars(
                    select(PeppolIncomingDocument)
                    .where(PeppolIncomingDocument.company_id == company.id)
                    .order_by(PeppolIncomingDocument.id)
                )
            )
            for ehf_doc in incoming_ehf:
                safe_inv = sanitise_filename(ehf_doc.invoice_number or str(ehf_doc.id))
                xml_arc = add_bytes(
                    f"mottatt/ehf/id{ehf_doc.id}_{safe_inv}.xml",
                    ehf_doc.ehf_xml.encode("utf-8"),
                )
                status_map = {"ny": "ubehandlet", "bokfort": "bokfort", "avvist": "avvist"}
                incoming_json.append(
                    {
                        "source": "ehf",
                        "sender_name": ehf_doc.seller_name or "",
                        "sender_orgnr": ehf_doc.seller_orgnr or "",
                        "invoice_number": ehf_doc.invoice_number or "",
                        "invoice_date": (
                            ehf_doc.issue_date.isoformat() if ehf_doc.issue_date else None
                        ),
                        "due_date": ehf_doc.due_date.isoformat() if ehf_doc.due_date else None,
                        "currency_code": ehf_doc.currency or "NOK",
                        "net_amount": _dec_str(ehf_doc.net_amount),
                        "vat_amount": _dec_str(ehf_doc.vat_amount),
                        "gross_amount": _dec_str(ehf_doc.gross_amount),
                        "kid": ehf_doc.payment_reference or "",
                        "bank_account": ehf_doc.seller_bank_account or "",
                        "status": status_map.get(ehf_doc.status.value, "ubehandlet"),
                        "ehf_xml_path": xml_arc,
                        "archive_path": None,
                        "voucher_key": (
                            tx_key_by_pk.get(ehf_doc.voucher_id) if ehf_doc.voucher_id else None
                        ),
                    }
                )

            incoming_mail = list(
                await db.scalars(
                    select(IncomingMailDocument)
                    .where(IncomingMailDocument.company_id == company.id)
                    .order_by(IncomingMailDocument.id)
                )
            )
            for mail_doc in incoming_mail:
                safe_name = sanitise_filename(mail_doc.filename, content_type=mail_doc.content_type)
                m_target = f"mottatt/epost/id{mail_doc.id}_{safe_name}"
                m_bytes, m_missing = await _load_or_missing(
                    storage, mail_doc.storage_key, label=f"mottatt e-postvedlegg id {mail_doc.id}"
                )
                m_arc: str | None = None
                if m_bytes is not None:
                    m_arc = add_bytes(m_target, m_bytes)
                elif m_missing is not None:
                    add_bytes(f"{m_target}.mangler.txt", m_missing.encode("utf-8"))
                    warnings.append(f"Mangler mottatt e-postvedlegg id {mail_doc.id}.")
                status_map = {"ny": "ubehandlet", "bokfort": "bokfort", "avvist": "avvist"}
                incoming_json.append(
                    {
                        "source": "epost",
                        "sender_name": mail_doc.sender_name or mail_doc.sender_email,
                        "sender_orgnr": "",
                        "invoice_number": "",
                        "description": mail_doc.subject,
                        "status": status_map.get(mail_doc.status.value, "ubehandlet"),
                        "original_filename": mail_doc.filename,
                        "archive_path": m_arc,
                        "ehf_xml_path": None,
                        "voucher_key": (
                            tx_key_by_pk.get(mail_doc.voucher_id) if mail_doc.voucher_id else None
                        ),
                    }
                )
            add_json("data/mottatt.json", incoming_json)

            # 11. Payroll (GDPR: fnr_masked ONLY, never fnr_encrypted!) + payslip PDFs
            employees = list(
                await db.scalars(
                    select(Employee).where(Employee.company_id == company.id).order_by(Employee.id)
                )
            )
            payroll_runs = list(
                await db.scalars(
                    select(PayrollRun)
                    .options(selectinload(PayrollRun.lines))
                    .where(
                        PayrollRun.company_id == company.id,
                        PayrollRun.status != PayrollRunStatus.UTKAST.value,
                    )
                    .order_by(PayrollRun.year, PayrollRun.month, PayrollRun.id)
                )
            )
            if year is not None:
                payroll_runs = [r for r in payroll_runs if r.year == year]
            runs_json: list[dict[str, Any]] = []
            for run in payroll_runs:
                run_lines_json: list[dict[str, Any]] = []
                for pl in run.lines:
                    payslip_arc: str | None = None
                    if pl.payslip_storage_key:
                        safe_emp = sanitise_filename(pl.employee_name)
                        p_target = (
                            f"lonn/{run.year}/{run.period}_kjoring{run.id}_"
                            f"ansatt{pl.employee_id}_{safe_emp}.pdf"
                        )
                        p_bytes, p_missing = await _load_or_missing(
                            storage,
                            pl.payslip_storage_key,
                            label=f"lønnsslipp {run.period} linje id {pl.id}",
                        )
                        if p_bytes is not None:
                            payslip_arc = add_bytes(p_target, p_bytes)
                        elif p_missing is not None:
                            add_bytes(f"{p_target}.mangler.txt", p_missing.encode("utf-8"))
                            warnings.append(f"Mangler lønnsslipp {run.period} linje id {pl.id}.")
                    run_lines_json.append(
                        {
                            "employee_name": pl.employee_name,
                            "gross_taxable": _dec_str(pl.gross_salary),
                            "tax_withheld": _dec_str(pl.forskuddstrekk),
                            "net_pay": _dec_str(pl.net_pay),
                            "aga_amount": _dec_str(pl.aga_amount),
                            "feriepenger_accrued": _dec_str(pl.feriepenger_accrued),
                            "otp_amount": _dec_str(pl.otp_amount),
                            "payslip_path": payslip_arc,
                        }
                    )
                runs_json.append(
                    {
                        "year": run.year,
                        "month": run.month,
                        "pay_date": run.payday.isoformat(),
                        "status": run.status,
                        "total_gross": _dec_str(run.total_gross),
                        "total_tax_withheld": _dec_str(run.total_forskuddstrekk),
                        "total_net_pay": _dec_str(run.total_net),
                        "total_aga": _dec_str(run.total_aga),
                        "voucher_key": (
                            tx_key_by_pk.get(run.transaction_pk) if run.transaction_pk else None
                        ),
                        "lines": run_lines_json,
                    }
                )
            add_json(
                "data/lonn.json",
                {
                    "employees": [
                        {
                            "employee_number": emp.employee_number or "",
                            "full_name": emp.full_name,
                            "email": emp.email or "",
                            "fnr_masked": emp.fnr_masked,
                            "is_active": emp.is_active,
                        }
                        for emp in employees
                    ],
                    "runs": runs_json,
                },
            )

            # 12. Statutory filings & receipts
            filings_json: dict[str, list[dict[str, Any]]] = {
                "mva": [],
                "skattemelding": [],
                "rf1086": [],
                "aarsregnskap": [],
                "amelding": [],
            }
            mva_filings = list(
                await db.scalars(
                    select(MvaFiling)
                    .options(selectinload(MvaFiling.documents))
                    .where(MvaFiling.company_id == company.id)
                    .order_by(MvaFiling.year, MvaFiling.period_index, MvaFiling.id)
                )
            )
            for mf in mva_filings:
                prefix = f"innleveringer/mva/{mf.year}-termin{mf.period_index}-id{mf.id}"
                mva_xml: str | None = (
                    add_bytes(f"{prefix}/melding.xml", mf.melding_xml.encode("utf-8"))
                    if mf.melding_xml
                    else None
                )
                doc_arcs: list[str] = []
                for mdoc in mf.documents:
                    safe_m = (
                        f"{sanitise_filename(mdoc.data_type)}_{sanitise_filename(mdoc.filename)}"
                    )
                    t = f"{prefix}/{safe_m}"
                    c, miss = await _load_or_missing(
                        storage, mdoc.storage_key, label=f"MVA-dokument id {mdoc.id}"
                    )
                    if c is not None:
                        doc_arcs.append(add_bytes(t, c))
                    elif miss is not None:
                        add_bytes(f"{t}.mangler.txt", miss.encode("utf-8"))
                        warnings.append(f"Mangler MVA-dokument id {mdoc.id}.")
                filings_json["mva"].append(
                    {
                        "year": mf.year,
                        "term": mf.period_index,
                        "status": mf.status,
                        "xml_path": mva_xml,
                        "documents": doc_arcs,
                    }
                )

            skatt_filings = list(
                await db.scalars(
                    select(SkattemeldingFiling)
                    .options(selectinload(SkattemeldingFiling.documents))
                    .where(SkattemeldingFiling.company_id == company.id)
                    .order_by(SkattemeldingFiling.year, SkattemeldingFiling.id)
                )
            )
            for sf in skatt_filings:
                prefix = f"innleveringer/skattemelding/{sf.year}-id{sf.id}"
                skatt_xml: str | None = (
                    add_bytes(f"{prefix}/skattemelding.xml", sf.request_xml.encode("utf-8"))
                    if sf.request_xml
                    else None
                )
                doc_arcs = []
                for sdoc in sf.documents:
                    safe_s = (
                        f"{sanitise_filename(sdoc.data_type)}_{sanitise_filename(sdoc.filename)}"
                    )
                    t = f"{prefix}/{safe_s}"
                    c, miss = await _load_or_missing(
                        storage, sdoc.storage_key, label=f"skattemelding-dokument id {sdoc.id}"
                    )
                    if c is not None:
                        doc_arcs.append(add_bytes(t, c))
                    elif miss is not None:
                        add_bytes(f"{t}.mangler.txt", miss.encode("utf-8"))
                        warnings.append(f"Mangler skattemelding-dokument id {sdoc.id}.")
                filings_json["skattemelding"].append(
                    {
                        "year": sf.year,
                        "status": sf.status,
                        "xml_path": skatt_xml,
                        "documents": doc_arcs,
                    }
                )

            skatt_atts = list(
                await db.scalars(
                    select(SkattemeldingAttachment)
                    .where(SkattemeldingAttachment.company_id == company.id)
                    .order_by(SkattemeldingAttachment.year, SkattemeldingAttachment.id)
                )
            )
            for satt in skatt_atts:
                safe_sa = sanitise_filename(satt.filename)
                t = f"innleveringer/skattemelding/{satt.year}_vedlegg_id{satt.id}_{safe_sa}"
                c, miss = await _load_or_missing(
                    storage, satt.storage_key, label=f"skattemelding-vedlegg id {satt.id}"
                )
                if c is not None:
                    add_bytes(t, c)
                elif miss is not None:
                    add_bytes(f"{t}.mangler.txt", miss.encode("utf-8"))
                    warnings.append(f"Mangler skattemelding-vedlegg id {satt.id}.")

            rf_filings = list(
                await db.scalars(
                    select(AksjonaerFiling)
                    .options(selectinload(AksjonaerFiling.documents))
                    .where(AksjonaerFiling.company_id == company.id)
                    .order_by(AksjonaerFiling.year, AksjonaerFiling.id)
                )
            )
            for rf in rf_filings:
                safe_cls = sanitise_filename(rf.share_class_code)
                prefix = f"innleveringer/rf-1086/{rf.year}-klasse{safe_cls}-id{rf.id}"
                rf_xml: str | None = (
                    add_bytes(f"{prefix}/hovedskjema.xml", rf.hovedskjema_xml.encode("utf-8"))
                    if rf.hovedskjema_xml
                    else None
                )
                for rdoc in rf.documents:
                    rtype = sanitise_filename(rdoc.document_type)
                    rname = sanitise_filename(rdoc.filename)
                    t = f"{prefix}/{rtype}_{rname}"
                    c, miss = await _load_or_missing(
                        storage, rdoc.storage_key, label=f"RF-1086-dokument id {rdoc.id}"
                    )
                    if c is not None:
                        add_bytes(t, c)
                    elif miss is not None:
                        add_bytes(f"{t}.mangler.txt", miss.encode("utf-8"))
                        warnings.append(f"Mangler RF-1086-dokument id {rdoc.id}.")
                filings_json["rf1086"].append(
                    {"year": rf.year, "status": rf.status, "xml_path": rf_xml}
                )

            aars_filings = list(
                await db.scalars(
                    select(AarsregnskapFiling)
                    .options(selectinload(AarsregnskapFiling.documents))
                    .where(AarsregnskapFiling.company_id == company.id)
                    .order_by(AarsregnskapFiling.year, AarsregnskapFiling.id)
                )
            )
            for af in aars_filings:
                prefix = f"innleveringer/aarsregnskap/{af.year}-id{af.id}"
                aars_xml: str | None = (
                    add_bytes(f"{prefix}/hovedskjema.xml", af.hovedskjema_xml.encode("utf-8"))
                    if af.hovedskjema_xml
                    else None
                )
                if af.underskjema_xml:
                    add_bytes(f"{prefix}/underskjema.xml", af.underskjema_xml.encode("utf-8"))
                for adoc in af.documents:
                    atype = sanitise_filename(adoc.document_type)
                    aname = sanitise_filename(adoc.filename)
                    t = f"{prefix}/{atype}_{aname}"
                    c, miss = await _load_or_missing(
                        storage, adoc.storage_key, label=f"årsregnskap-dokument id {adoc.id}"
                    )
                    if c is not None:
                        add_bytes(t, c)
                    elif miss is not None:
                        add_bytes(f"{t}.mangler.txt", miss.encode("utf-8"))
                        warnings.append(f"Mangler årsregnskap-dokument id {adoc.id}.")
                filings_json["aarsregnskap"].append(
                    {"year": af.year, "status": af.status, "xml_path": aars_xml}
                )

            amelding_subs = list(
                await db.scalars(
                    select(AmeldingSubmission)
                    .where(AmeldingSubmission.company_id == company.id)
                    .order_by(
                        AmeldingSubmission.year, AmeldingSubmission.month, AmeldingSubmission.id
                    )
                )
            )
            for am in amelding_subs:
                prefix = f"innleveringer/amelding/{am.period}-id{am.id}"
                if am.a02_xml_storage_key:
                    c, miss = await _load_or_missing(
                        storage, am.a02_xml_storage_key, label=f"a-melding A02 id {am.id}"
                    )
                    if c is not None:
                        add_bytes(f"{prefix}/a02.xml", c)
                    elif miss is not None:
                        add_bytes(f"{prefix}/a02.xml.mangler.txt", miss.encode("utf-8"))
                        warnings.append(f"Mangler A02 XML for a-melding id {am.id}.")
                if am.a03_storage_key:
                    c, miss = await _load_or_missing(
                        storage, am.a03_storage_key, label=f"a-melding A03 id {am.id}"
                    )
                    if c is not None:
                        add_bytes(f"{prefix}/a03.json", c)
                    elif miss is not None:
                        add_bytes(f"{prefix}/a03.json.mangler.txt", miss.encode("utf-8"))
                        warnings.append(f"Mangler A03 kvittering for a-melding id {am.id}.")
                filings_json["amelding"].append(
                    {"year": am.year, "month": am.month, "status": am.status}
                )
            add_json("data/innleveringer.json", filings_json)

            # 13. Previously imported documents + company logo
            imported_docs = list(
                await db.scalars(
                    select(ImportedDocument)
                    .where(ImportedDocument.company_id == company.id)
                    .order_by(ImportedDocument.path, ImportedDocument.id)
                )
            )
            for imp_doc in imported_docs:
                rel = _safe_relative_path(imp_doc.path, fallback=imp_doc.filename)
                target = f"importerte-dokumenter/{rel}"
                c, miss = await _load_or_missing(
                    storage, imp_doc.storage_key, label=f"importert dokument id {imp_doc.id}"
                )
                if c is not None:
                    add_bytes(target, c)
                elif miss is not None:
                    add_bytes(f"{target}.mangler.txt", miss.encode("utf-8"))
                    warnings.append(f"Mangler importert dokument id {imp_doc.id}.")

            logo_arc: str | None = None
            if company.logo_storage_key:
                ext = _EXT_FOR_MIME.get(company.logo_content_type or "", ".jpg")
                logo_bytes, logo_missing = await _load_or_missing(
                    storage, company.logo_storage_key, label="selskapslogo"
                )
                if logo_bytes is not None:
                    logo_arc = add_bytes(f"selskap/logo{ext}", logo_bytes)
                elif logo_missing is not None:
                    warnings.append("Mangler selskapslogo i dokumentlageret.")

            # 14. Company & fiscal years metadata
            series = await db.scalar(
                select(DocumentSeries).where(DocumentSeries.company_id == company.id)
            )
            year_series_rows = list(
                await db.scalars(
                    select(DocumentYearSeries)
                    .where(DocumentYearSeries.company_id == company.id)
                    .order_by(DocumentYearSeries.year)
                )
            )
            vat_period_map = {
                "toMaaneder": "alminnelig",
                "maaned": "maanedlig",
                "aar": "aarstermin",
            }
            company_json = {
                "name": company.name,
                "orgnr": company.orgnr,
                "org_form": (
                    company.organisation_form or ("PRIVAT" if company.is_private else "AS")
                ),
                "address": company.address_line or "",
                "postal_code": company.postal_code or "",
                "city": company.city or "",
                "country": company.country or "NO",
                "email": company.email or "",
                "phone": company.phone or "",
                "website": company.website or "",
                "currency_code": company.currency_code or "NOK",
                "in_foretaksregisteret": company.in_foretaksregisteret,
                "vat_registered": company.vat_registered,
                "vat_registered_from": (
                    company.vat_registered_from.isoformat() if company.vat_registered_from else None
                ),
                "vat_registered_until": (
                    company.vat_registered_until.isoformat()
                    if company.vat_registered_until
                    else None
                ),
                "vat_period_type": (
                    "primaernaering"
                    if company.vat_category == "primaernaering"
                    else vat_period_map.get(company.vat_period_type, "alminnelig")
                ),
                "industry_code": company.industry_code or "",
                "landbruk": bool(company.landbruk),
                "next_invoice_number": series.next_number if series is not None else 1,
                "invoice_number_format": (
                    series.number_format.value
                    if series is not None
                    else DEFAULT_DOCUMENT_NUMBER_FORMAT.value
                ),
                "invoice_year_series": [
                    {"year": row.year, "next_number": row.next_number} for row in year_series_rows
                ],
                "first_financial_year": min(fiscal_years) if fiscal_years else None,
                "logo_path": logo_arc,
                "bank_accounts": bank_accounts_json,
                "fiscal_years": [
                    {
                        "year": fy,
                        "start_date": (
                            fy_by_year[fy].start_date.isoformat()
                            if fy in fy_by_year
                            else f"{fy}-01-01"
                        ),
                        "end_date": (
                            fy_by_year[fy].end_date.isoformat()
                            if fy in fy_by_year
                            else f"{fy}-12-31"
                        ),
                        "status": (
                            "closed"
                            if (fy in fy_by_year and fy_by_year[fy].closed_at is not None)
                            else "open"
                        ),
                    }
                    for fy in fiscal_years
                ],
            }
            add_json("data/selskap.json", company_json)

            counts = {
                "accounts": len(accounts_json),
                "dimensions": len(dimensions_json),
                "parties": len(parties_json),
                "products": len(products_json),
                "vouchers": len(vouchers_json),
                "voucher_lines": total_lines,
                "attachments": attachments_exported,
                "sales_invoices": len(invoices_json),
                "supplier_invoices": len(si_json),
                "fixed_assets": len(assets_json),
                "bank_accounts": len(bank_accounts_json),
                "incoming_documents": len(incoming_json),
            }

            # 15. README.txt (plain Norwegian bokmål, no stress accents or em dashes)
            local_stamp = moment.astimezone(_OSLO).strftime("%d.%m.%Y kl. %H:%M")
            years_label = (
                ", ".join(str(y) for y in fiscal_years) if fiscal_years else "Ingen posteringer"
            )
            readme_lines = [
                "REGNSKAPSDUMP FRA MYNTOS",
                "========================",
                "",
                f"Selskap: {company.name}" if company.orgnr else f"Navn: {company.name}",
                (
                    f"Organisasjonsnummer: {_fmt_orgnr(company.orgnr)}"
                    if company.orgnr
                    else "Type: Privatperson uten organisasjonsnummer"
                ),
                f"Eksportert fra: Myntos {__version__}",
                f"Eksportert: {local_stamp} (norsk tid)",
                f"Regnskapsår: {years_label}",
                "",
                "INNHOLD I ARKIVET",
                "-----------------",
                f"- Kontoer: {counts['accounts']}",
                f"- Kunder og leverandører: {counts['parties']}",
                f"- Produkter: {counts['products']}",
                f"- Bilag: {counts['vouchers']} ({counts['voucher_lines']} posteringslinjer)",
                f"- Bilagsvedlegg (PDF/bilder): {counts['attachments']}",
                f"- Utgående fakturaer / kreditnotaer: {counts['sales_invoices']}",
                f"- Leverandørfakturaer: {counts['supplier_invoices']}",
                f"- Anleggsmidler: {counts['fixed_assets']}",
                f"- Mottatte dokumenter: {counts['incoming_documents']}",
                "",
                "MAPPESTRUKTUR",
                "-------------",
                "- bilag/: Alle opplastede bilagsvedlegg (PDF og bilder) sortert på år og bilag.",
                "- fakturaer/: Utstedte fakturaer og kreditnotaer "
                "(PDF, EHF XML, vedlegg, purringer).",
                "- rapporter/: Norske CSV-rapporter "
                "(saldobalanse, hovedbok, bilagsjournal, lister).",
                "- bank/: Arkiverte kontoutskrifter (camt.053) og OCR-filer.",
                "- mottatt/: Mottatte EHF-fakturaer og e-postvedlegg.",
                "- lonn/: Arkiverte lønnsslipper som PDF (uten fødselsnummer).",
                "- innleveringer/: Arkiverte XML-filer og kvitteringer for offentlige oppgaver.",
                "- data/: Strukturerte JSON-filer for tapsfri import til Myntos eller Kronel.",
                "- manifest.json: Maskinlesbar innholdsfortegnelse med SHA-256-kontrollsummer.",
                "",
                "Arkivet kan importeres direkte i Myntos (Importer Myntos-dump) "
                "og Kronel (Flytt fra Myntos).",
                "Inneholder personopplysninger og regnskapsdokumentasjon "
                "(bokføringsloven § 13). Oppbevar filen trygt.",
            ]
            if warnings:
                readme_lines.extend(["", "MERKNADER", "---------", *[f"- {w}" for w in warnings]])
            readme_lines.extend(["", "SHA-256 KONTROLLSUMMER", "----------------------"])
            for path, meta in sorted(files_meta.items()):
                readme_lines.append(f"{meta['sha256']}  {path}")
            readme_lines.append("")
            add_bytes("README.txt", "\n".join(readme_lines).encode("utf-8"))

            # 16. Root manifest.json
            manifest = {
                "format": DUMP_FORMAT,
                "format_version": DUMP_FORMAT_VERSION,
                "source_program": "myntos",
                "source_program_name": "Myntos",
                "source_version": __version__,
                "exported_at": moment.isoformat(),
                "includes_saft": False,
                "company": {
                    "name": company.name,
                    "orgnr": company.orgnr,
                    "org_form": (
                        company.organisation_form or ("PRIVAT" if company.is_private else "AS")
                    ),
                    "currency_code": company.currency_code or "NOK",
                },
                "fiscal_years": fiscal_years,
                "counts": counts,
                "warnings": warnings,
                "files": files_meta,
            }
            manifest_info = zipfile.ZipInfo(filename="manifest.json", date_time=zip_time)
            manifest_info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(
                manifest_info, json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
            )

        spool.seek(0)
        return RegnskapDump(
            filename=dump_filename(company.orgnr, moment, year=year, company_id=company.id),
            spool=spool,
            file_count=len(files_meta) + 1,
        )
    except Exception:
        spool.close()
        raise
