"""TOCTOU snapshotters for year-end, FX revaluation, tax settlement, MVA import, and connectors.

Companion module to :mod:`myntos.auth._approval_fingerprints_ops` keeping every
auth snapshot module concise and well below the file-size cap. Covers:

- ``connection_id`` (:func:`snap_commerce_connection` covering provider, status,
  ``auto_post``, ``config_json``, and linked company bank accounts)
- ``POST .../mva/hent-fra-altinn`` (when ``dry_run=false``, hashing live VAT
  year overview, SAF-T proposals, and closing state)
- ``POST .../mva/importer-xml`` (when ``book_settlement=true`` or
  ``dry_run=false``, parsing uploaded XML bytes and hashing the target VAT
  period's live ledger melding, filings, and closing state)
- ``POST .../arsavslutning`` (full read-only :func:`closing.plan_closing`)
- ``POST .../arsavslutning/gjenapning`` (target/later ``FinancialYear`` rows
  and standing ``AVS`` closing vouchers)
- ``POST .../leverandorfaktura/valutavurdering`` (local open foreign-currency
  AR/AP positions and standing FX revaluation vouchers without external HTTP)
- ``POST .../avstemming/skatteoppgjor`` (read-only
  :func:`skatt_booking.preview_skatteoppgjor`)
- ``POST .../inngaende-balanse/reversering`` (standing opening balance + first
  financial year)
- ``POST .../landbruk/{telling,uttak}/reversering`` (standing farm count /
  private withdrawals + financial year status)
"""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable, Sequence
from typing import Any
from urllib.parse import parse_qs

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.auth._approval_fingerprints_ops_payroll import (
    opt_str as _str,
)
from myntos.auth._approval_fingerprints_ops_payroll import (
    parse_body_date,
    parse_body_decimal,
)
from myntos.core.clock import oslo_today
from myntos.domain.arsoppgjor import buskap, closing, opening, uttak
from myntos.domain.avstemming import skatt_booking
from myntos.domain.koblinger import service as koblinger_service
from myntos.domain.ledger.chart import CLOSING_JOURNAL_ID
from myntos.domain.ledger.models import Company, CompanyBankAccount, FinancialYear, Journal
from myntos.domain.ledger.models import Transaction as GlTransaction
from myntos.domain.ledger.posting import ZERO
from myntos.domain.leverandor import revaluation as fx_revaluation
from myntos.domain.lonn.models import Employee, PayrollSettings
from myntos.domain.mva import altinn_import
from myntos.domain.mva import elsewhere as mva_elsewhere
from myntos.domain.mva import naering as mva_naering
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.errors import InvalidPeriodError, MeldingNotBuildableError
from myntos.domain.mva.periods import parse_period_type
from myntos.domain.timer import service as timer_service
from myntos.skattemelding.models import SkattemeldingFiling

SnapshotFn = Callable[[AsyncSession, Company, str, int], Awaitable[dict[str, Any]]]
CoerceIntFn = Callable[[Any], int | None]
CoerceBoolFn = Callable[[Any], bool | None]
JsonSafeFn = Callable[[Any], Any]


def _extract_uploaded_file_bytes(
    files: Sequence[Any] | None, field_name: str = "file"
) -> bytes | None:
    """Return raw bytes for ``field_name`` from held ``AgentApprovalFile`` rows (ignoring bilag)."""
    if not files:
        return None
    fallback: bytes | None = None
    for item in files:
        if getattr(item, "attach", False):
            continue
        content = getattr(item, "content", None)
        if not isinstance(content, (bytes, bytearray)):
            continue
        raw = bytes(content)
        item_field = getattr(item, "field", None) or getattr(item, "field_name", None)
        if item_field == field_name:
            return raw
        if fallback is None:
            fallback = raw
    return fallback


async def snap_commerce_connection(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    """Snapshot mutable connector configuration, auto-post state, and company bank accounts."""
    conn = await koblinger_service.get_connection(db, company, pk)
    bank_accounts = list(
        await db.scalars(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == company.id)
            .order_by(CompanyBankAccount.id.asc())
        )
    )
    return {
        "kind": "commerce_connection",
        "id": conn.id,
        "provider": conn.provider,
        "display_name": conn.display_name,
        "status": conn.status,
        "auto_post": bool(conn.auto_post),
        "config_json": conn.config_json,
        "company_bank_accounts": [
            {
                "id": ba.id,
                "account": ba.account,
                "iban": ba.iban,
                "effective_ledger_account": ba.effective_ledger_account,
                "is_primary": bool(ba.is_primary),
            }
            for ba in bank_accounts
        ],
    }


async def snap_mva_altinn_sync(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
    coerce_bool: CoerceBoolFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot live VAT year overview & proposals for ``POST .../mva/hent-fra-altinn``."""
    raw_dry = parsed.get("dry_run")
    is_dry_run = True if raw_dry is None else bool(coerce_bool(raw_dry))
    book_settlement = bool(coerce_bool(parsed.get("book_settlement")))
    if is_dry_run:
        return []

    year = coerce_int(parsed.get("year"))
    naering_code = parsed.get("naering")
    naering_arg = naering_code if isinstance(naering_code, str) else None
    today = oslo_today()
    if year is None:
        return [
            {
                "kind": "mva_altinn_sync",
                "invalid_payload": True,
                "raw_year": _str(parsed.get("year")),
                "book_settlement": book_settlement,
            }
        ]

    try:
        setup = await mva_naering.load(db, company)
        chosen = setup.get(naering_arg)
        closed_at = await mva_service.financial_year_closed_at(db, company, year)
        summaries = await mva_service.year_overview(db, company, year, chosen, setup)
        proposals = await mva_elsewhere.proposals(db, company, summaries, setup)
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [
            {
                "kind": "mva_altinn_sync",
                "year": year,
                "naering": naering_arg,
                "book_settlement": book_settlement,
                "as_of_date": _str(today),
                "error": type(exc).__name__,
            }
        ]

    return [
        {
            "kind": "mva_altinn_sync",
            "year": year,
            "naering": naering_arg,
            "category": chosen.category.value,
            "book_settlement": book_settlement,
            "as_of_date": _str(today),
            "closed_at": _str(closed_at),
            "periods": [
                {
                    "termin": summary.termin.index,
                    "period_type": summary.termin.period_type.value,
                    "is_past": bool(mva_service.is_past(summary.termin, today)),
                    "content_hash": mva_service.content_hash(summary.melding),
                    "fastsatt_merverdiavgift": _str(summary.melding.fastsatt_merverdiavgift),
                    "booked_output_vat": _str(summary.melding.booked_output_vat),
                    "booked_input_vat": _str(summary.melding.booked_input_vat),
                    "rounding": _str(summary.melding.rounding),
                    "latest_filing_id": summary.latest.id if summary.latest is not None else None,
                    "latest_status": summary.latest.status if summary.latest is not None else None,
                    "proposal_voucher_pk": (
                        prop.voucher_pk
                        if (prop := proposals.get(summary.termin.index)) is not None
                        else None
                    ),
                }
                for summary in summaries
            ],
        }
    ]


async def snap_mva_importer_xml(
    db: AsyncSession,
    company: Company,
    query: str | None,
    files: Sequence[Any] | None,
    *,
    coerce_bool: CoerceBoolFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot uploaded XML + target VAT period's live ledger for ``POST .../mva/importer-xml``."""
    qs = parse_qs(query or "", keep_blank_values=True)
    raw_dry = qs.get("dry_run", [None])[-1]
    is_dry_run = True if raw_dry is None else bool(coerce_bool(raw_dry))
    raw_book = qs.get("book_settlement", [None])[-1]
    book_settlement = bool(coerce_bool(raw_book))
    if is_dry_run and not book_settlement:
        return []

    raw_bytes = _extract_uploaded_file_bytes(files, field_name="file")
    if raw_bytes is None:
        return [
            {
                "kind": "mva_importer_xml",
                "invalid_payload": True,
                "missing_file": True,
                "book_settlement": book_settlement,
                "dry_run": is_dry_run,
            }
        ]

    xml_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    try:
        parsed_xml = altinn_import.parse_mva_melding_xml(raw_bytes, expected_orgnr=company.orgnr)
        setup = await mva_naering.load(db, company)
        chosen = setup.get(parsed_xml.category)
        parsed_period_type = parse_period_type(parsed_xml.period_type)
        if parsed_period_type is not chosen.period_type:
            raise InvalidPeriodError(
                f"period_type mismatch: {parsed_period_type.value} != {chosen.period_type.value}"
            )
        period_ = chosen.termin(parsed_xml.year, parsed_xml.termin)
        melding = None
        try:
            melding = await mva_service.build_melding(db, company, period_, chosen, setup)
        except MeldingNotBuildableError:
            melding = None
        filings = await mva_service.filings_for(db, company, period_, chosen, setup)
        closed_at = await mva_service.financial_year_closed_at(db, company, parsed_xml.year)
        proposal_voucher_pk: int | None = None
        if melding is not None:
            summary = mva_service.PeriodSummary(
                termin=period_,
                deadline=period_.deadline(chosen.category),
                melding=melding,
                latest=None,
                filed=None,
            )
            prop = (await mva_elsewhere.proposals(db, company, [summary], setup)).get(period_.index)
            if prop is not None:
                proposal_voucher_pk = prop.voucher_pk
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [
            {
                "kind": "mva_importer_xml",
                "xml_sha256": xml_sha256,
                "book_settlement": book_settlement,
                "dry_run": is_dry_run,
                "error": type(exc).__name__,
                "error_detail": str(exc),
            }
        ]

    return [
        {
            "kind": "mva_importer_xml",
            "xml_sha256": xml_sha256,
            "book_settlement": book_settlement,
            "dry_run": is_dry_run,
            "year": parsed_xml.year,
            "termin": parsed_xml.termin,
            "period_type": period_.period_type.value,
            "category": chosen.category.value,
            "closed_at": _str(closed_at),
            "content_hash": mva_service.content_hash(melding) if melding is not None else None,
            "fastsatt_merverdiavgift": (
                _str(melding.fastsatt_merverdiavgift) if melding is not None else None
            ),
            "booked_output_vat": _str(melding.booked_output_vat) if melding is not None else None,
            "booked_input_vat": _str(melding.booked_input_vat) if melding is not None else None,
            "rounding": _str(melding.rounding) if melding is not None else None,
            "proposal_voucher_pk": proposal_voucher_pk,
            "filings": [
                {
                    "id": f.id,
                    "status": f.status,
                    "settlement_transaction_pk": f.settlement_transaction_pk,
                }
                for f in filings
            ],
        }
    ]


async def snap_arsavslutning_close(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
    coerce_bool: CoerceBoolFn,
    json_safe: JsonSafeFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot the computed year-end closing plan for ``POST .../arsavslutning``."""
    aar = coerce_int(parsed.get("aar"))
    if aar is None:
        return [
            {
                "kind": "arsavslutning_close",
                "invalid_payload": True,
                "raw_aar": _str(parsed.get("aar")),
            }
        ]

    raw_tax = parsed.get("skattekostnad")
    tax = ZERO if raw_tax is None else parse_body_decimal(raw_tax)
    if tax is None:
        return [
            {
                "kind": "arsavslutning_close",
                "invalid_payload": True,
                "year": aar,
                "raw_skattekostnad": _str(raw_tax),
            }
        ]

    raw_temp = parsed.get("midlertidige_forskjeller")
    temp_diff = None if raw_temp is None else parse_body_decimal(raw_temp)
    if (
        raw_temp is not None
        and not (isinstance(raw_temp, str) and not raw_temp.strip())
        and (temp_diff is None)
    ):
        return [
            {
                "kind": "arsavslutning_close",
                "invalid_payload": True,
                "year": aar,
                "raw_midlertidige_forskjeller": _str(raw_temp),
            }
        ]

    rec_dta = bool(coerce_bool(parsed.get("balansefor_utsatt_skattefordel")))
    today = oslo_today()
    try:
        plan = await closing.plan_closing(
            db,
            company=company,
            year=aar,
            today=today,
            tax=tax,
            temporary_differences=temp_diff,
            recognize_deferred_tax_asset=rec_dta,
        )
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [
            {
                "kind": "arsavslutning_close",
                "year": aar,
                "as_of_date": _str(today),
                "error": type(exc).__name__,
            }
        ]
    return [
        {
            "kind": "arsavslutning_close",
            "year": aar,
            "as_of_date": _str(today),
            "plan": json_safe(plan),
        }
    ]


async def snap_arsavslutning_reopen(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
) -> list[dict[str, Any]]:
    """Snapshot financial years >= ``aar`` and standing ``AVS`` closing vouchers for reopen."""
    aar = coerce_int(parsed.get("aar"))
    if aar is None:
        return [
            {
                "kind": "arsavslutning_reopen",
                "invalid_payload": True,
                "raw_aar": _str(parsed.get("aar")),
            }
        ]

    years = list(
        await db.scalars(
            select(FinancialYear)
            .where(FinancialYear.company_id == company.id, FinancialYear.year >= aar)
            .order_by(FinancialYear.year.asc())
        )
    )
    reversal = aliased(GlTransaction, name="closing_rev_snap")
    standing_vouchers = list(
        await db.scalars(
            select(GlTransaction)
            .join(Journal, Journal.id == GlTransaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == CLOSING_JOURNAL_ID,
                GlTransaction.financial_year == aar,
                GlTransaction.posted_at.is_not(None),
                GlTransaction.reverses_transaction_pk.is_(None),
                ~select(reversal.id)
                .where(reversal.reverses_transaction_pk == GlTransaction.id)
                .exists(),
            )
            .order_by(
                case((GlTransaction.voucher_type == closing.DISPOSITION_VOUCHER_TYPE, 0), else_=1),
                GlTransaction.id.desc(),
            )
        )
    )
    return [
        {
            "kind": "arsavslutning_reopen",
            "year": aar,
            "years": [{"year": fy.year, "closed_at": _str(fy.closed_at)} for fy in years],
            "standing_closing_vouchers": [
                {
                    "id": tx.id,
                    "transaction_id": tx.transaction_id,
                    "voucher_type": tx.voucher_type,
                    "gl_posting_date": _str(tx.gl_posting_date),
                }
                for tx in standing_vouchers
            ],
        }
    ]


async def snap_fx_revaluation(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    json_safe: JsonSafeFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot local open FX AR/AP positions and standing revaluations (zero external HTTP)."""
    as_of_date = parse_body_date(parsed.get("as_of_date"))
    if as_of_date is None:
        return [
            {
                "kind": "fx_revaluation",
                "invalid_payload": True,
                "raw_as_of_date": _str(parsed.get("as_of_date")),
            }
        ]
    try:
        ar_positions = await fx_revaluation._open_customer_fx_positions(
            db, company=company, as_of_date=as_of_date
        )
        ap_positions = await fx_revaluation._open_supplier_fx_positions(
            db, company=company, as_of_date=as_of_date
        )
        standing_same = await fx_revaluation._reval_vouchers_standing(
            db, company=company, as_of_date=as_of_date, prior_years_only=False
        )
        standing_prior = await fx_revaluation._reval_vouchers_standing(
            db, company=company, as_of_date=as_of_date, prior_years_only=True
        )
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [
            {
                "kind": "fx_revaluation",
                "as_of_date": _str(as_of_date),
                "error": type(exc).__name__,
            }
        ]
    return [
        {
            "kind": "fx_revaluation",
            "as_of_date": _str(as_of_date),
            "ar_positions": json_safe(ar_positions),
            "ap_positions": json_safe(ap_positions),
            "standing_same": json_safe(standing_same),
            "standing_prior": json_safe(standing_prior),
        }
    ]


async def snap_skatteoppgjor(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
    coerce_bool: CoerceBoolFn,
    json_safe: JsonSafeFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot read-only ``preview_skatteoppgjor`` lines & 2500/2540 ledger balances."""
    if coerce_bool(parsed.get("preview_only")):
        return []

    income_year = coerce_int(parsed.get("income_year"))
    settlement_date = parse_body_date(parsed.get("settlement_date"))
    assessed_tax = parse_body_decimal(parsed.get("assessed_tax"))
    if income_year is None or settlement_date is None or assessed_tax is None:
        return [
            {
                "kind": "skatteoppgjor",
                "invalid_payload": True,
                "raw_income_year": _str(parsed.get("income_year")),
                "raw_settlement_date": _str(parsed.get("settlement_date")),
                "raw_assessed_tax": _str(parsed.get("assessed_tax")),
            }
        ]

    raw_adv = parsed.get("advance_tax_paid")
    advance_tax_paid = None if raw_adv is None else parse_body_decimal(raw_adv)
    raw_prov = parsed.get("provision_booked")
    provision_booked = None if raw_prov is None else parse_body_decimal(raw_prov)
    raw_int = parsed.get("interest_amount")
    interest_amount = ZERO if raw_int is None else parse_body_decimal(raw_int)
    if (
        (raw_adv is not None and advance_tax_paid is None)
        or (raw_prov is not None and provision_booked is None)
        or interest_amount is None
    ):
        return [
            {
                "kind": "skatteoppgjor",
                "invalid_payload": True,
                "income_year": income_year,
                "settlement_date": _str(settlement_date),
            }
        ]

    raw_dir = parsed.get("settlement_direction")
    direction: skatt_booking.SettlementDirection | None = (
        raw_dir if raw_dir in ("restskatt", "tilgode", "oppgjort") else None
    )
    book_bank = bool(coerce_bool(parsed.get("book_bank_settlement")))
    description = parsed.get("description") if isinstance(parsed.get("description"), str) else None

    try:
        plan = await skatt_booking.preview_skatteoppgjor(
            db,
            company=company,
            income_year=income_year,
            settlement_date=settlement_date,
            assessed_tax=assessed_tax,
            advance_tax_paid=advance_tax_paid,
            provision_booked=provision_booked,
            interest_amount=interest_amount,
            settlement_direction=direction,
            book_bank_settlement=book_bank,
            description=description,
        )
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [
            {
                "kind": "skatteoppgjor",
                "income_year": income_year,
                "settlement_date": _str(settlement_date),
                "error": type(exc).__name__,
            }
        ]
    return [
        {
            "kind": "skatteoppgjor",
            "income_year": income_year,
            "settlement_date": _str(settlement_date),
            "plan": json_safe(plan),
        }
    ]


async def snap_inngaende_balanse_reversering(
    db: AsyncSession,
    company: Company,
    *,
    json_safe: JsonSafeFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot standing opening balance state and first financial year for reversal."""
    try:
        st = await opening.state(db, company=company)
        fy = await opening.first_year(db, company)
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [{"kind": "inngaende_balanse_reversering", "error": type(exc).__name__}]
    return [
        {
            "kind": "inngaende_balanse_reversering",
            "first_year": (
                {"year": fy.year, "closed_at": _str(fy.closed_at)} if fy is not None else None
            ),
            "state": json_safe(st),
        }
    ]


async def snap_landbruk_reversering(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
    json_safe: JsonSafeFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot standing farm count or private-withdrawal state for reversal."""
    is_telling = normalized_path.endswith("/landbruk/telling/reversering")
    kind = "landbruk_telling_reversering" if is_telling else "landbruk_uttak_reversering"
    aar = coerce_int(parsed.get("aar"))
    if aar is None:
        return [{"kind": kind, "invalid_payload": True, "raw_aar": _str(parsed.get("aar"))}]

    fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id, FinancialYear.year == aar
        )
    )
    fy_snap = {"year": fy.year, "closed_at": _str(fy.closed_at)} if fy is not None else None
    try:
        st = (
            await buskap.state(db, company=company, year=aar)
            if is_telling
            else await uttak.state(db, company=company, year=aar)
        )
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [
            {
                "kind": kind,
                "year": aar,
                "financial_year": fy_snap,
                "error": type(exc).__name__,
            }
        ]
    return [
        {
            "kind": kind,
            "year": aar,
            "financial_year": fy_snap,
            "state": json_safe(st),
        }
    ]


async def snap_landbruk_post(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
    coerce_bool: CoerceBoolFn,
    json_safe: JsonSafeFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot live 31 Dec balances/standing state for ``POST .../landbruk/{telling,uttak}``."""
    is_telling = normalized_path.endswith("/landbruk/telling")
    kind = "landbruk_telling_post" if is_telling else "landbruk_uttak_post"
    aar = coerce_int(parsed.get("aar"))
    korriger = bool(coerce_bool(parsed.get("korriger")))
    if aar is None:
        return [
            {
                "kind": kind,
                "invalid_payload": True,
                "raw_aar": _str(parsed.get("aar")),
                "korriger": korriger,
            }
        ]

    fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id, FinancialYear.year == aar
        )
    )
    fy_snap = (
        {"year": fy.year, "end_date": _str(fy.end_date), "closed_at": _str(fy.closed_at)}
        if fy is not None
        else None
    )
    vat_snap: dict[str, Any] | None = None
    if not is_telling:
        try:
            setup = await mva_naering.load(db, company)
            vat_snap = {
                "vat_registered": bool(company.vat_registered),
                "vat_registered_from": _str(company.vat_registered_from),
                "is_split": bool(setup.is_split),
                "main_category": setup.main.category.value,
                "main_period_type": setup.main.period_type.value,
                "second_category": setup.second.category.value if setup.second else None,
            }
        except Exception as exc:
            if not (isinstance(exc, LookupError) or is_handled_error(exc)):
                raise
            vat_snap = {
                "vat_registered": bool(company.vat_registered),
                "vat_registered_from": _str(company.vat_registered_from),
                "setup_error": type(exc).__name__,
            }
    try:
        st = (
            await buskap.state(db, company=company, year=aar)
            if is_telling
            else await uttak.state(db, company=company, year=aar)
        )
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [
            {
                "kind": kind,
                "year": aar,
                "korriger": korriger,
                "financial_year": fy_snap,
                "vat_setup": vat_snap,
                "error": type(exc).__name__,
            }
        ]
    return [
        {
            "kind": kind,
            "year": aar,
            "korriger": korriger,
            "financial_year": fy_snap,
            "vat_setup": vat_snap,
            "state": json_safe(st),
        }
    ]


async def snap_inngaende_balanse_post(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    files: Sequence[Any] | None,
    *,
    coerce_bool: CoerceBoolFn,
    json_safe: JsonSafeFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot standing IB state & first financial year for ``/inngaende-balanse{,/csv}``."""
    is_csv = normalized_path.endswith("/inngaende-balanse/csv")
    kind = "inngaende_balanse_csv" if is_csv else "inngaende_balanse_post"
    file_sha256: str | None = None
    if is_csv:
        raw_file = _extract_uploaded_file_bytes(files, field_name="file")
        if raw_file is not None:
            file_sha256 = hashlib.sha256(raw_file).hexdigest()
    korriger = None if is_csv else bool(coerce_bool(parsed.get("korriger")))
    try:
        st = await opening.state(db, company=company)
        fy = await opening.first_year(db, company)
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [
            {
                "kind": kind,
                "korriger": korriger,
                "file_sha256": file_sha256,
                "error": type(exc).__name__,
            }
        ]
    return [
        {
            "kind": kind,
            "korriger": korriger,
            "file_sha256": file_sha256,
            "first_year": (
                {
                    "year": fy.year,
                    "start_date": _str(fy.start_date),
                    "closed_at": _str(fy.closed_at),
                }
                if fy is not None
                else None
            ),
            "state": json_safe(st),
        }
    ]


async def snap_arsavslutning_opplosning(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
) -> list[dict[str, Any]]:
    """Snapshot ``wound_up_on``, financial years, and tax filings for ``/opplosning{,/angre}``."""
    is_undo = normalized_path.endswith("/arsavslutning/opplosning/angre")
    kind = "arsavslutning_opplosning_angre" if is_undo else "arsavslutning_opplosning"
    years = list(
        await db.scalars(
            select(FinancialYear)
            .where(FinancialYear.company_id == company.id)
            .order_by(FinancialYear.year.asc())
        )
    )
    target_year = (
        company.wound_up_on.year
        if company.wound_up_on is not None
        else (years[-1].year if years else None)
    )
    filings: list[SkattemeldingFiling] = []
    if target_year is not None:
        filings = list(
            await db.scalars(
                select(SkattemeldingFiling)
                .where(
                    SkattemeldingFiling.company_id == company.id,
                    SkattemeldingFiling.year == target_year,
                )
                .order_by(SkattemeldingFiling.id.asc())
            )
        )
    return [
        {
            "kind": kind,
            "wound_up_on": _str(company.wound_up_on),
            "years": [
                {
                    "year": fy.year,
                    "start_date": _str(fy.start_date),
                    "end_date": _str(fy.end_date),
                    "closed_at": _str(fy.closed_at),
                }
                for fy in years
            ],
            "filings": [{"id": f.id, "year": f.year, "status": f.status} for f in filings],
        }
    ]


async def snap_periodisering_create(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    snap_voucher: SnapshotFn,
    coerce_positive_int: CoerceIntFn,
    coerce_bool: CoerceBoolFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot due-date cutoff and/or linked source voucher for ``POST .../periodisering``."""
    raw_due = parsed.get("bokfor_forfalte")
    due_bool = False if raw_due is None else coerce_bool(raw_due)
    raw_src = parsed.get("source_transaction_id")
    has_src = raw_src is not None and not (isinstance(raw_src, str) and not raw_src.strip())
    if due_bool is False and not has_src:
        return []

    snap: dict[str, Any] = {
        "kind": "periodisering_create",
        "bokfor_forfalte": True if due_bool is None else bool(due_bool),
    }
    if due_bool is None or due_bool:
        snap["as_of_date"] = _str(oslo_today())
    if has_src:
        src_pk = coerce_positive_int(raw_src)
        if src_pk is None:
            snap["invalid_source_transaction_id"] = _str(raw_src)
        else:
            try:
                snap["source_voucher"] = await snap_voucher(db, company, normalized_path, src_pk)
            except Exception as exc:
                if not (isinstance(exc, LookupError) or is_handled_error(exc)):
                    raise
                snap["source_voucher"] = {"pk": src_pk, "missing": True}
    return [snap]


async def snap_lonn_nav_refusjon_create(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_positive_int: CoerceIntFn,
) -> list[dict[str, Any]]:
    """Snapshot live AGA settings and employee for ``POST .../lonn/nav-refusjon``."""
    raw_aga_amt = parsed.get("aga_refund_amount")
    raw_aga_rate = parsed.get("aga_rate")
    auto_aga = (
        raw_aga_amt is None or (isinstance(raw_aga_amt, str) and not raw_aga_amt.strip())
    ) and (raw_aga_rate is None or (isinstance(raw_aga_rate, str) and not raw_aga_rate.strip()))
    emp_pk = coerce_positive_int(parsed.get("employee_id"))
    if not auto_aga and emp_pk is None:
        return []
    settings_row = await db.scalar(
        select(PayrollSettings).where(PayrollSettings.company_id == company.id)
    )
    emp_row = (
        await db.scalar(
            select(Employee).where(Employee.id == emp_pk, Employee.company_id == company.id)
        )
        if emp_pk is not None
        else None
    )
    return [
        {
            "kind": "lonn_nav_refusjon_create",
            "auto_aga": auto_aga,
            "aga_zone": settings_row.aga_zone if settings_row is not None else "1",
            "aga_beregningsregel": (
                settings_row.aga_beregningsregel if settings_row is not None else None
            ),
            "employee_id": emp_pk,
            "employee_exists": emp_row is not None,
        }
    ]


async def snap_mva_tilbakegaaende(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    snap_voucher: SnapshotFn,
    coerce_positive_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot company VAT registration & referenced purchase vouchers for ``/tilbakegaaende``."""
    raw_items = parsed.get("items")
    source_vouchers: list[dict[str, Any]] = []
    if isinstance(raw_items, list):
        seen_pks: set[int] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            raw_src = item.get("source_transaction_id")
            if raw_src is None or (isinstance(raw_src, str) and not raw_src.strip()):
                continue
            src_pk = coerce_positive_int(raw_src)
            if src_pk is None:
                source_vouchers.append({"invalid_source_transaction_id": _str(raw_src)})
                continue
            if src_pk in seen_pks:
                continue
            seen_pks.add(src_pk)
            try:
                source_vouchers.append(await snap_voucher(db, company, normalized_path, src_pk))
            except Exception as exc:
                if not (isinstance(exc, LookupError) or is_handled_error(exc)):
                    raise
                source_vouchers.append({"pk": src_pk, "missing": True})
    return [
        {
            "kind": "mva_tilbakegaaende",
            "vat_registered": bool(company.vat_registered),
            "vat_registered_from": _str(company.vat_registered_from),
            "source_vouchers": source_vouchers,
        }
    ]


async def snap_rebill_expense(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    expense = await timer_service.get_rebill_expense(db, company=company, expense_id=pk)
    return {
        "kind": "project_rebill_expense",
        "id": expense.id,
        "project_id": expense.project_id,
        "description": expense.description,
        "cost_amount": _str(expense.cost_amount),
    }
