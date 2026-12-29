"""Brokerage trade-history CSV preview matcher and atomic ``VERD`` importer.

Re-exports :func:`parse_broker_csv` and row types from :mod:`._csv_parser` and
provides the company-scoped preview matcher (:func:`preview_broker_csv`) and
atomic ledger importer (:func:`import_broker_csv`) built strictly on top of
:mod:`myntos.domain.verdipapirer.service`.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.chart import BANK_ACCOUNT, LONG_TERM_SHARES_ACCOUNT, MARKET_SHARES_ACCOUNT
from myntos.domain.ledger.company_submodels import BankAccountKind
from myntos.domain.ledger.models import Account, Company, CompanyBankAccount
from myntos.domain.verdipapirer import service
from myntos.domain.verdipapirer._csv_parser import (
    _KIND_ORDER,
    MAX_CSV_ROWS,
    MAX_CSV_UPLOAD_BYTES,
    BrokerCsvParseResult,
    BrokerCsvRow,
    BrokerDialect,
    CsvEventKind,
    CsvImportableKind,
    CsvRowStatus,
    clean_ext_id,
    clean_isin,
    norm_core,
    norm_name,
    parse_broker_csv,
)
from myntos.domain.verdipapirer.errors import InvalidOwnedSecurityError
from myntos.domain.verdipapirer.models import OwnedSecurity, SecurityEventType, SecurityType
from myntos.domain.verdipapirer.service._common import (
    _CENT,
    _QTY_QUANT,
    _ZERO_QTY,
    ZERO,
    CostMethod,
    _check_qty,
    _lock_open_company,
    _money,
    _reject_control_chars,
    _resolve_payment_account,
)

__all__ = [
    "MAX_CSV_ROWS",
    "MAX_CSV_UPLOAD_BYTES",
    "BrokerCsvImportResult",
    "BrokerCsvImportRowInput",
    "BrokerCsvImportedRow",
    "BrokerCsvParseResult",
    "BrokerCsvPreviewResult",
    "BrokerCsvRow",
    "BrokerDialect",
    "CsvEventKind",
    "CsvImportableKind",
    "CsvRowStatus",
    "PreviewNewSecurity",
    "import_broker_csv",
    "parse_broker_csv",
    "preview_broker_csv",
]

_EXT_ID_TAG_RE = re.compile(r"\[ref:([^\]\s]{1,80})\]")


@dataclass(frozen=True)
class PreviewNewSecurity:
    key: str
    name: str
    isin: str | None
    country_code: str
    suggested_security_type: str
    suggested_account_code: str
    suggested_fritaksmetoden_eligible: bool
    row_count: int
    warning: str


@dataclass(frozen=True)
class BrokerCsvPreviewResult:
    company_id: int
    filename: str
    detected_broker: BrokerDialect
    broker_label: str
    encoding: str
    delimiter: str
    default_cash_account_code: str
    total_raw_rows: int
    ready_count: int
    duplicate_count: int
    skipped_count: int
    needs_review_count: int
    warnings: tuple[str, ...]
    new_securities: tuple[PreviewNewSecurity, ...]
    rows: tuple[BrokerCsvRow, ...]


@dataclass(frozen=True)
class BrokerCsvImportRowInput:
    row_index: int
    event_kind: CsvImportableKind
    event_date: date
    gross_amount: Decimal
    security_id: int | None = None
    security_name: str | None = None
    isin: str | None = None
    security_type: str | None = None
    account_code: str | None = None
    country_code: str | None = None
    fritaksmetoden_eligible: bool | None = None
    quantity: Decimal = _ZERO_QTY
    fee_amount: Decimal = ZERO
    withholding_tax: Decimal = ZERO
    income_account: str | None = None
    cost_method: CostMethod | None = None
    external_id: str | None = None
    note: str | None = None
    include: bool = True


@dataclass(frozen=True)
class BrokerCsvImportedRow:
    row_index: int
    event_kind: CsvImportableKind
    event_date: date
    security_id: int
    security_name: str
    event_id: int
    voucher_id: int
    voucher_no: str
    gross_amount: Decimal
    fee_amount: Decimal
    withholding_tax: Decimal


@dataclass(frozen=True)
class BrokerCsvImportResult:
    company_id: int
    journal: str
    cash_account_code: str
    created_securities: tuple[OwnedSecurity, ...]
    imported_rows: tuple[BrokerCsvImportedRow, ...]
    skipped_duplicates: int
    skipped_excluded: int


def _stamp_note(note: str | None, ext_id: str | None) -> str | None:
    ext, cleaned = clean_ext_id(ext_id), (note or "").strip()
    if not ext:
        return cleaned[:500] or None
    tag = f"[ref:{ext}]"
    if tag in cleaned:
        return cleaned[:500]
    return f"{cleaned[: 500 - len(tag) - 1].rstrip()} {tag}" if cleaned else tag


def _suggest_defaults(company: Company, name: str, isin: str | None) -> tuple[str, str, str, bool]:
    _ = company
    cc = isin[:2] if isin and len(isin) >= 2 and isin[:2].isalpha() else "NO"
    low = name.lower()
    if any(t in low for t in ("rentefond", "obligasjonsfond", "likviditetsfond", "bond")):
        st = SecurityType.RENTEFOND.value
    elif any(t in low for t in ("obligasjon", "frn")):
        st = SecurityType.OBLIGASJON.value
    elif any(t in low for t in ("fond", "indeks", "index", "etf", "ucits")):
        st = SecurityType.AKSJEFOND.value
    else:
        st = SecurityType.AKSJE_NORSK.value if cc == "NO" else SecurityType.AKSJE_UTENLANDSK.value
    acct = (
        MARKET_SHARES_ACCOUNT
        if st in {"aksje_norsk", "aksje_utenlandsk", "aksjefond"}
        else LONG_TERM_SHARES_ACCOUNT
    )
    # Rule 12 safe default: never grant sktl. § 2-38 fritaksmetoden implicitly on
    # unverified CSV rows (e.g. missing-ISIN foreign stocks, funds, ETNs, or ENK).
    return st, acct, cc, False


def _register_sec_in_tables(
    sec: OwnedSecurity,
    tables: tuple[
        dict[str, OwnedSecurity], dict[str, OwnedSecurity], dict[str, list[OwnedSecurity]]
    ],
) -> None:
    by_isin, by_name, by_core = tables
    if sec.isin:
        by_isin[sec.isin.strip().upper()] = sec
    by_name[norm_name(sec.name)] = sec
    core = norm_core(sec.name)
    bucket = by_core.setdefault(core, [])
    if sec not in bucket:
        bucket.append(sec)


def _lookup_match(
    secs: Sequence[OwnedSecurity],
) -> tuple[dict[str, OwnedSecurity], dict[str, OwnedSecurity], dict[str, list[OwnedSecurity]]]:
    by_isin: dict[str, OwnedSecurity] = {}
    by_name: dict[str, OwnedSecurity] = {}
    by_core: dict[str, list[OwnedSecurity]] = {}
    for s in secs:
        if s.isin:
            by_isin[s.isin.strip().upper()] = s
        by_name[norm_name(s.name)] = s
        by_core.setdefault(norm_core(s.name), []).append(s)
    return by_isin, by_name, by_core


def _match_sec(
    isin: str | None,
    name: str,
    tables: tuple[
        dict[str, OwnedSecurity], dict[str, OwnedSecurity], dict[str, list[OwnedSecurity]]
    ],
) -> OwnedSecurity | None:
    by_isin, by_name, by_core = tables
    if isin and isin.upper() in by_isin:
        return by_isin[isin.upper()]
    if (norm := norm_name(name)) and norm in by_name:
        return by_name[norm]
    hits = by_core.get(norm_core(name), [])
    return hits[0] if len(hits) == 1 else None


def _net_amt(ev_type: str, gross: Decimal, fee: Decimal, wht: Decimal) -> Decimal:
    if ev_type == SecurityEventType.KJOP.value:
        return (gross + fee).quantize(_CENT)
    if ev_type == SecurityEventType.SALG.value:
        return (gross - fee).quantize(_CENT)
    return (gross - wht).quantize(_CENT)


def _fingerprints(
    secs: Sequence[OwnedSecurity],
) -> tuple[set[str], Counter[tuple[date, str, int, Decimal, Decimal]]]:
    ext_ids: set[str] = set()
    tuples: Counter[tuple[date, str, int, Decimal, Decimal]] = Counter()
    for s in secs:
        for tx in s.transactions:
            if tx.reversal_transaction_pk is not None:
                continue
            if tx.note and (m := _EXT_ID_TAG_RE.search(tx.note)):
                ext_ids.add(m.group(1))
                # Keep tagged events out of untagged tuple counts so two distinct
                # same-day fills with different external_ids never collide.
                continue
            qty = (
                tx.quantity.quantize(_QTY_QUANT) if tx.event_type in {"kjop", "salg"} else _ZERO_QTY
            )
            net = _net_amt(tx.event_type, tx.gross_amount, tx.fee_amount, tx.withholding_tax)
            tuples[(tx.event_date, tx.event_type, s.id, qty, net)] += 1
    return ext_ids, tuples


async def _default_cash_account(db: AsyncSession, company: Company) -> str:
    ba = await db.scalar(
        select(CompanyBankAccount)
        .where(
            CompanyBankAccount.company_id == company.id,
            CompanyBankAccount.account_kind == BankAccountKind.AKSJEMEGLER.value,
        )
        .order_by(CompanyBankAccount.id.asc())
    )
    if ba is not None:
        return ba.effective_ledger_account
    acc = await db.scalar(
        select(Account).where(
            Account.company_id == company.id,
            Account.account_number == "1960",
            Account.is_active.is_(True),
            kontoplan.bank_accounts_clause(),
        )
    )
    return acc.account_number if acc is not None else BANK_ACCOUNT


async def preview_broker_csv(
    db: AsyncSession, *, company: Company, content: bytes, filename: str | None = None
) -> BrokerCsvPreviewResult:
    """Parse a brokerage CSV/TSV and match against ``company``'s securities without writing."""
    parsed = parse_broker_csv(content, filename=filename)
    secs = await service.list_securities(db, company=company)
    tables = _lookup_match(secs)
    ext_ids, tuples = _fingerprints(secs)
    remaining = Counter(tuples)
    default_cash = await _default_cash_account(db, company)

    enriched: list[BrokerCsvRow] = []
    new_map: dict[str, tuple[str, str | None, str, str, str, bool, int]] = {}
    new_core_to_key: dict[str, str] = {}
    counts: dict[CsvRowStatus, int] = {"ready": 0, "duplicate": 0, "skipped": 0, "needs_review": 0}

    for r in parsed.rows:
        if r.event_kind in {"cash_transfer", "unsupported"}:
            counts["skipped"] += 1
            enriched.append(r)
            continue
        matched = _match_sec(r.isin, r.security_name, tables)
        warns = list(r.warnings)
        if matched is not None:
            st, sa, cc, sf = (
                matched.security_type,
                matched.account_code,
                matched.country_code,
                matched.fritaksmetoden_eligible,
            )
            will_create = False
        else:
            st, sa, cc, sf = _suggest_defaults(company, r.security_name, r.isin)
            will_create = True
            core_k = norm_core(r.security_name)
            key = r.isin or new_core_to_key.get(core_k) or core_k
            if key:
                # Coalesce rows for the same new security when one carries an ISIN
                # and another only carries the name.
                if r.isin and core_k in new_map and r.isin not in new_map:
                    popped = new_map.pop(core_k)
                    new_map[r.isin] = (
                        r.security_name or popped[0],
                        r.isin,
                        cc,
                        st,
                        sa,
                        sf,
                        popped[6] + 1,
                    )
                    new_core_to_key[core_k] = r.isin
                else:
                    prev = new_map.get(key)
                    cnt = (prev[6] + 1) if prev else 1
                    best_isin = r.isin or (prev[1] if prev else None)
                    best_name = r.security_name or (prev[0] if prev else "")
                    new_map[key] = (
                        best_name,
                        best_isin,
                        prev[2] if prev and not r.isin else cc,
                        prev[3] if prev and not r.isin else st,
                        prev[4] if prev and not r.isin else sa,
                        sf,
                        cnt,
                    )
                    if core_k:
                        new_core_to_key[core_k] = key
            warns.append(
                "Verdipapiret finnes ikke i registeret ennå. "
                "Kontroller type, konto og fritaksmetoden før opprettelse."
            )

        already = False
        qk = r.quantity.quantize(_QTY_QUANT) if r.event_kind != "utbytte" else _ZERO_QTY
        fp = (
            (r.event_date, r.event_kind, matched.id, qk, r.net_amount.quantize(_CENT))
            if matched is not None and r.event_date is not None and not r.needs_review
            else None
        )
        if r.external_id and r.external_id in ext_ids:
            already = True
        elif fp is not None and remaining[fp] > 0:
            remaining[fp] -= 1
            already = True
        elif r.external_id:
            ext_ids.add(r.external_id)
        status: CsvRowStatus = (
            "duplicate" if already else ("needs_review" if r.needs_review else "ready")
        )
        counts[status] += 1
        enriched.append(
            replace(
                r,
                status=status,
                matched_security_id=matched.id if matched else None,
                matched_security_name=matched.name if matched else None,
                will_create_security=will_create,
                suggested_security_type=st,
                suggested_account_code=sa,
                suggested_country_code=cc,
                suggested_fritaksmetoden_eligible=sf,
                already_imported=already,
                warnings=tuple(warns),
            )
        )

    new_secs = tuple(
        PreviewNewSecurity(
            k,
            nm,
            isin,
            cc,
            st,
            sa,
            sf,
            cnt,
            "Nytt verdipapir: kontroller verdipapirtype, balansekonto (1350/1810) "
            "og fritaksmetoden (skatteloven § 2-38) før bokføring.",
        )
        for k, (nm, isin, cc, st, sa, sf, cnt) in new_map.items()
    )
    warns_out = list(parsed.warnings)
    if new_secs:
        warns_out.append(
            f"{len(new_secs)} verdipapir finnes ikke i registeret fra før. "
            "Kontroller foreslått type, konto og fritaksmetoden før du importerer."
        )
    fname = (
        re.sub(r"[\x00-\x1f\x7f]+", "", (filename or "handelshistorikk.csv")).strip()[:255]
        or "handelshistorikk.csv"
    )
    return BrokerCsvPreviewResult(
        company.id,
        fname,
        parsed.detected_broker,
        parsed.broker_label,
        parsed.encoding,
        parsed.delimiter,
        default_cash,
        parsed.total_raw_rows,
        counts["ready"],
        counts["duplicate"],
        counts["skipped"],
        counts["needs_review"],
        tuple(warns_out),
        new_secs,
        tuple(enriched),
    )


async def import_broker_csv(
    db: AsyncSession,
    *,
    company: Company,
    rows: Sequence[BrokerCsvImportRowInput],
    cash_account_code: str | None = None,
    create_missing_securities: bool = False,
    cost_method: CostMethod = "fifo",
    skip_duplicates: bool = True,
    created_by_user_id: int | None = None,
) -> BrokerCsvImportResult:
    """Atomically post confirmed brokerage CSV rows through the ``VERD`` domain service."""
    if not rows:
        raise InvalidOwnedSecurityError("ingen transaksjoner valgt for import")
    if cost_method not in {"fifo", "snitt"}:
        raise InvalidOwnedSecurityError("beregningsmetode må være «fifo» eller «snitt»")
    _reject_control_chars(cash_account_code)

    # Lock the open Company row FOR UPDATE to serialize concurrent CSV imports
    # against each other and refuse concurrently closed books.
    company = await _lock_open_company(db, company)

    pay_acc = await _resolve_payment_account(
        db,
        company=company,
        payment_account=cash_account_code or await _default_cash_account(db, company),
    )
    existing = await service.list_securities(db, company=company, populate_existing=True)
    by_id, tables = {s.id: s for s in existing}, _lookup_match(existing)
    ext_ids, tuples = _fingerprints(existing)

    targets: list[tuple[BrokerCsvImportRowInput, OwnedSecurity | None, str]] = []
    skipped_excluded = 0
    for row in rows:
        if not row.include:
            skipped_excluded += 1
            continue
        _validate_row(row)
        if row.security_id is not None and row.security_id not in by_id:
            await service.get_security(db, company=company, security_id=row.security_id)
        target = (
            by_id.get(row.security_id)
            if row.security_id is not None
            else _match_sec(clean_isin(row.isin), row.security_name or "", tables)
        )
        sec_key = clean_isin(row.isin) or norm_core(row.security_name or "")
        if target is None:
            if not create_missing_securities:
                lbl = (row.security_name or row.isin or "ukjent").strip()
                raise InvalidOwnedSecurityError(
                    f"rad {row.row_index}: verdipapiret «{lbl}» finnes ikke i registeret. "
                    "Velg et eksisterende verdipapir eller sett create_missing_securities til true"
                )
            if not (row.security_name or "").strip():
                raise InvalidOwnedSecurityError(
                    f"rad {row.row_index}: verdipapiret mangler navn og kan ikke opprettes"
                )
        targets.append((row, target, sec_key))
    if not targets:
        raise InvalidOwnedSecurityError("ingen transaksjoner valgt for import")
    targets.sort(key=lambda x: (x[0].event_date, _KIND_ORDER[x[0].event_kind], x[0].row_index))

    created_secs: list[OwnedSecurity] = []
    imported: list[BrokerCsvImportedRow] = []
    skipped_dups = 0

    async with db.begin_nested():
        for row, matched, _sec_key in targets:
            sec = matched or _match_sec(clean_isin(row.isin), row.security_name or "", tables)
            ext = clean_ext_id(row.external_id)
            if skip_duplicates and ext and ext in ext_ids:
                skipped_dups += 1
                continue
            if skip_duplicates and sec is not None:
                qk = row.quantity.quantize(_QTY_QUANT) if row.event_kind != "utbytte" else _ZERO_QTY
                net = _net_amt(
                    row.event_kind, row.gross_amount, row.fee_amount, row.withholding_tax
                )
                fp = (row.event_date, row.event_kind, sec.id, qk, net)
                if tuples[fp] > 0:
                    tuples[fp] -= 1
                    skipped_dups += 1
                    continue
            if sec is None:
                nm, isin = (row.security_name or "").strip(), clean_isin(row.isin)
                dt, da, dc, _df = _suggest_defaults(company, nm, isin)
                sec = await service.create_security(
                    db,
                    company=company,
                    created_by_user_id=created_by_user_id,
                    data=service.SecurityInput(
                        security_type=row.security_type or dt,
                        name=nm,
                        isin=isin,
                        country_code=(row.country_code or dc).upper(),
                        account_code=row.account_code or da,
                        broker_account_number=pay_acc.account_number,
                        # Rule 12 safe default: never grant fritaksmetoden implicitly.
                        fritaksmetoden_eligible=(
                            False
                            if row.fritaksmetoden_eligible is None
                            else row.fritaksmetoden_eligible
                        ),
                    ),
                )
                created_secs.append(sec)
                by_id[sec.id] = sec
                _register_sec_in_tables(sec, tables)

            note = _stamp_note(row.note, ext)
            if row.event_kind == "kjop":
                sec, ev, tx = await service.record_security_purchase(
                    db,
                    company=company,
                    security_id=sec.id,
                    created_by_user_id=created_by_user_id,
                    data=service.SecurityPurchaseInput(
                        row.event_date,
                        row.quantity,
                        row.gross_amount,
                        row.fee_amount,
                        pay_acc.account_number,
                        note,
                    ),
                )
            elif row.event_kind == "salg":
                sec, ev, tx = await service.record_security_sale(
                    db,
                    company=company,
                    security_id=sec.id,
                    created_by_user_id=created_by_user_id,
                    data=service.SecuritySaleInput(
                        row.event_date,
                        row.quantity,
                        row.gross_amount,
                        row.fee_amount,
                        pay_acc.account_number,
                        row.cost_method or cost_method,
                        note,
                    ),
                )
            else:
                sec, ev, tx = await service.record_security_dividend(
                    db,
                    company=company,
                    security_id=sec.id,
                    created_by_user_id=created_by_user_id,
                    data=service.SecurityDividendInput(
                        row.event_date,
                        row.gross_amount,
                        row.withholding_tax,
                        pay_acc.account_number,
                        row.income_account,
                        note,
                    ),
                )
            # Expire cached ORM collection so subsequent FIFO sales reload newly flushed buy lots.
            db.expire(sec, ["transactions"])
            if ext:
                ext_ids.add(ext)
            imported.append(
                BrokerCsvImportedRow(
                    row.row_index,
                    row.event_kind,
                    row.event_date,
                    sec.id,
                    sec.name,
                    ev.id,
                    tx.id,
                    tx.transaction_id,
                    ev.gross_amount,
                    ev.fee_amount,
                    ev.withholding_tax,
                )
            )
    return BrokerCsvImportResult(
        company.id,
        "VERD",
        pay_acc.account_number,
        tuple(created_secs),
        tuple(imported),
        skipped_dups,
        skipped_excluded,
    )


def _validate_row(row: BrokerCsvImportRowInput) -> None:
    _reject_control_chars(row.security_name)
    _reject_control_chars(row.isin)
    _reject_control_chars(row.security_type)
    _reject_control_chars(row.account_code)
    _reject_control_chars(row.country_code)
    _reject_control_chars(row.income_account)
    _reject_control_chars(row.external_id)
    _reject_control_chars(row.note, multiline=True)
    if row.event_kind not in {"kjop", "salg", "utbytte"}:
        raise InvalidOwnedSecurityError(
            f"rad {row.row_index}: ukjent hendelsestype «{row.event_kind}» "
            "(bruk kjop, salg eller utbytte)"
        )
    # Enforce exact Decimal bounds and precision up front so duplicate checking
    # never overflows .quantize() or silently rounds invalid sub-øre payloads.
    gross = _money(row.gross_amount, "bruttobeløp", signed=False)
    _money(row.fee_amount, "kurtasje", signed=False)
    wht = _money(row.withholding_tax, "kildeskatt", signed=False)
    if row.event_kind in {"kjop", "salg"}:
        qty = _check_qty(row.quantity, positive=False)
        if qty <= _ZERO_QTY:
            raise InvalidOwnedSecurityError(
                f"rad {row.row_index}: antall andeler må være større enn null for kjøp og salg"
            )
    else:
        _check_qty(row.quantity, positive=False)
    if row.event_kind in {"kjop", "utbytte"} and gross <= ZERO:
        raise InvalidOwnedSecurityError(f"rad {row.row_index}: bruttobeløp må være større enn null")
    if row.event_kind == "utbytte" and wht >= gross:
        raise InvalidOwnedSecurityError(
            f"rad {row.row_index}: kildeskatt må være lavere enn brutto utbytte"
        )
