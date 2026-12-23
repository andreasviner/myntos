"""Prior-year carry-forward persistence (SkattemeldingGrunnlag) and prior-year XML import."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.amount_parse import parse_optional_decimal
from myntos.core.clock import utc_now
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg import saldo as saldo_module
from myntos.domain.anlegg.errors import AnleggError
from myntos.domain.ledger.models import Account, AccountType, Company
from myntos.skattemelding import codes
from myntos.skattemelding.errors import InvalidSkattemeldingImportError
from myntos.skattemelding.models import SkattemeldingGrunnlag
from myntos.skattemelding.naeringsspesifikasjon import ZERO, TemporaryDifferenceInput
from myntos.skattemelding.prior_import import ImportedSkattemeldingPrior

_SALDO_DEFAULT_ACCOUNTS: dict[str, tuple[str, ...]] = {
    "a": ("1280", "1250", "1200"),
    "b": ("1080", "1000"),
    "c": ("1230", "1238", "1200"),
    "c2": ("1238", "1230", "1200"),
    "d": ("1200", "1205", "1250", "1280"),
    "j": ("1120", "1100", "1105"),
}


def _opt_decimal(raw: Any) -> Decimal | None:
    try:
        parsed = parse_optional_decimal(raw)
    except ValueError as err:
        raise InvalidSkattemeldingImportError(f"ugyldig beløp: {raw!r}") from err
    return None if parsed is None else parsed.quantize(Decimal("0.01"))


def _decode_temp_diffs(
    raw_items: list[dict[str, Any]] | None,
) -> tuple[TemporaryDifferenceInput, ...]:
    out: list[TemporaryDifferenceInput] = []
    for entry in raw_items or ():
        if not isinstance(entry, dict):
            continue
        ftype = str(entry.get("type") or "").strip()
        if not ftype:
            continue
        try:
            regn = _opt_decimal(entry.get("regnskapsmessig"))
            skatt = _opt_decimal(entry.get("skattemessig"))
            regn_prev = _opt_decimal(entry.get("regnskapsmessig_forrige"))
            skatt_prev = _opt_decimal(entry.get("skattemessig_forrige"))
        except InvalidSkattemeldingImportError:
            continue
        besk = str(entry.get("beskrivelse") or "").strip()[:255] or None
        out.append(
            TemporaryDifferenceInput(
                type=ftype,
                regnskapsmessig=regn,
                skattemessig=skatt,
                regnskapsmessig_forrige=regn_prev,
                skattemessig_forrige=skatt_prev,
                beskrivelse=besk,
            )
        )
    return tuple(out)


def _encode_temp_diffs(
    items: Sequence[TemporaryDifferenceInput],
    *,
    code_year: int,
) -> list[dict[str, Any]]:
    valid_types = codes.by_code(code_year, codes.TEMPORARY_DIFFERENCE)
    encoded: list[dict[str, Any]] = []
    for item in items:
        ftype = item.type.strip()
        if ftype not in valid_types:
            raise InvalidSkattemeldingImportError(
                f"Ukjent midlertidig forskjellstype «{ftype}» for {code_year}."
            )
        encoded.append(
            {
                "type": ftype,
                "regnskapsmessig": (
                    str(item.regnskapsmessig.quantize(Decimal("0.01")))
                    if item.regnskapsmessig is not None
                    else None
                ),
                "skattemessig": (
                    str(item.skattemessig.quantize(Decimal("0.01")))
                    if item.skattemessig is not None
                    else None
                ),
                "regnskapsmessig_forrige": (
                    str(item.regnskapsmessig_forrige.quantize(Decimal("0.01")))
                    if item.regnskapsmessig_forrige is not None
                    else None
                ),
                "skattemessig_forrige": (
                    str(item.skattemessig_forrige.quantize(Decimal("0.01")))
                    if item.skattemessig_forrige is not None
                    else None
                ),
                "beskrivelse": (item.beskrivelse or "").strip()[:255] or None,
            }
        )
    return encoded


async def get_grunnlag_row(
    db: AsyncSession, *, company: Company, year: int
) -> SkattemeldingGrunnlag | None:
    row: SkattemeldingGrunnlag | None = await db.scalar(
        select(SkattemeldingGrunnlag).where(
            SkattemeldingGrunnlag.company_id == company.id,
            SkattemeldingGrunnlag.year == year,
        )
    )
    return row


async def upsert_grunnlag(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    user_id: int | None,
    fremfoert_underskudd: Decimal | None = None,
    set_fremfoert_underskudd: bool = False,
    midlertidige_forskjeller: Sequence[TemporaryDifferenceInput] | None = None,
    inngaaende_egenkapital_overstyring: Decimal | None = None,
    set_inngaaende_egenkapital: bool = False,
    source_info: dict[str, Any] | None = None,
) -> SkattemeldingGrunnlag:
    """Create or update prior-year carry-forward values for ``company`` and ``year``."""
    from myntos.skattemelding import service as skatt_service

    skatt_service.require_supported(year, company=company)
    code_year = skatt_service.default_schema_year(year, company=company)
    row = await get_grunnlag_row(db, company=company, year=year)
    if row is None:
        row = SkattemeldingGrunnlag(company_id=company.id, year=year)
        db.add(row)

    if set_fremfoert_underskudd:
        if fremfoert_underskudd is not None and fremfoert_underskudd < ZERO:
            raise InvalidSkattemeldingImportError(
                "Fremførbart underskudd fra tidligere år kan ikke være negativt."
            )
        row.fremfoert_underskudd = (
            fremfoert_underskudd.quantize(Decimal("0.01"))
            if fremfoert_underskudd is not None
            else None
        )

    if midlertidige_forskjeller is not None:
        row.midlertidige_forskjeller = _encode_temp_diffs(
            midlertidige_forskjeller, code_year=code_year
        )

    if set_inngaaende_egenkapital:
        row.inngaaende_egenkapital_overstyring = (
            inngaaende_egenkapital_overstyring.quantize(Decimal("0.01"))
            if inngaaende_egenkapital_overstyring is not None
            else None
        )

    if source_info is not None:
        row.source_info = dict(source_info)

    row.updated_by_user_id = user_id
    row.updated_at = utc_now()
    await db.flush()
    return row


async def _pick_asset_account(db: AsyncSession, company: Company, saldogruppe: str) -> str | None:
    preferred = _SALDO_DEFAULT_ACCOUNTS.get(saldogruppe, ())
    accounts = list(
        await db.scalars(
            select(Account).where(
                Account.company_id == company.id,
                Account.is_active.is_(True),
                Account.account_type == AccountType.EIENDEL,
            )
        )
    )
    by_number = {a.account_number: a for a in accounts}
    for cand in preferred:
        if cand in by_number:
            return cand
    for acc in sorted(accounts, key=lambda a: a.account_number):
        if acc.account_number[:2] in ("10", "11", "12"):
            return acc.account_number
    return None


async def apply_prior_year_import(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    user_id: int | None,
    imported: ImportedSkattemeldingPrior,
) -> tuple[SkattemeldingGrunnlag, list[str], int]:
    """Persist imported prior-year skattemelding values into SkattemeldingGrunnlag and register.

    Returns ``(row, notes, saldi_imported_count)``.
    """
    from myntos.skattemelding import service as skatt_service

    skatt_service.require_supported(year, company=company)
    code_year = skatt_service.default_schema_year(year, company=company)
    valid_temp_types = codes.by_code(code_year, codes.TEMPORARY_DIFFERENCE)

    notes = list(imported.notes)
    filtered_temp: list[TemporaryDifferenceInput] = []
    skipped_temp: list[str] = []
    for td in imported.midlertidige_forskjeller:
        if td.type in valid_temp_types:
            filtered_temp.append(
                TemporaryDifferenceInput(
                    type=td.type,
                    regnskapsmessig=td.regnskapsmessig,
                    skattemessig=td.skattemessig,
                    regnskapsmessig_forrige=td.regnskapsmessig_forrige,
                    skattemessig_forrige=td.skattemessig_forrige,
                    beskrivelse=td.beskrivelse,
                )
            )
        else:
            skipped_temp.append(td.type)
    if skipped_temp:
        notes.append(
            "Følgende midlertidige forskjellstyper finnes ikke i kodelisten for "
            f"{code_year} og ble hoppet over: {', '.join(skipped_temp)}."
        )

    opening_rows: list[anlegg_register.OpeningInput] = []
    individual_notes: list[str] = []
    for item in imported.saldi:
        if item.saldogruppe in anlegg_register.OPENING_GROUPS:
            acc_no = await _pick_asset_account(db, company, item.saldogruppe)
            if acc_no is None:
                notes.append(
                    f"Saldogruppe {item.saldogruppe} ({item.opening_value} kr) kunne ikke "
                    "legges i anleggsregisteret fordi selskapet mangler aktiv anleggskonto."
                )
                continue
            opening_rows.append(
                anlegg_register.OpeningInput(
                    saldogruppe=item.saldogruppe,
                    account_number=acc_no,
                    amount=item.opening_value,
                )
            )
        else:
            individual_notes.append(
                f"Saldogruppe {item.saldogruppe} ({item.label}: {item.opening_value} kr)"
            )
    if imported.gevinst_og_tapskonto is not None and imported.gevinst_og_tapskonto != ZERO:
        opening_rows.append(
            anlegg_register.OpeningInput(
                saldogruppe=saldo_module.GTK,
                account_number=None,
                amount=imported.gevinst_og_tapskonto,
            )
        )

    saldi_imported = 0
    if opening_rows:
        try:
            await anlegg_register.set_openings(
                db,
                company=company,
                year=year,
                rows=opening_rows,
                created_by_user_id=user_id,
            )
            saldi_imported = len(opening_rows)
            notes.append(
                f"Overførte {saldi_imported} inngående saldo(er) til anleggsregisteret for {year}."
            )
        except AnleggError as err:
            notes.append(
                f"Inngående saldogrupper kunne ikke lagres i anleggsregisteret for {year}: {err}"
            )

    if individual_notes:
        notes.append(
            "Enkeltdriftsmidler i gruppe e-i registreres per objekt under Anleggsmidler med "
            "inngående verdi: " + "; ".join(individual_notes) + "."
        )

    source_info = {
        "source": imported.source,
        "source_year": imported.source_year,
        "imported_at": utc_now().isoformat(),
        "saldi_imported": saldi_imported,
        "temp_diffs_imported": len(filtered_temp),
    }

    row = await upsert_grunnlag(
        db,
        company=company,
        year=year,
        user_id=user_id,
        fremfoert_underskudd=imported.fremfoert_underskudd,
        set_fremfoert_underskudd=imported.fremfoert_underskudd is not None,
        midlertidige_forskjeller=filtered_temp if imported.midlertidige_forskjeller else None,
        inngaaende_egenkapital_overstyring=imported.inngaaende_egenkapital,
        set_inngaaende_egenkapital=imported.inngaaende_egenkapital is not None,
        source_info=source_info,
    )
    return row, notes, saldi_imported
