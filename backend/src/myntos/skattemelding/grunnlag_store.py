"""Prior-year carry-forward persistence (SkattemeldingGrunnlag) and prior-year XML import."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.amount_parse import parse_optional_decimal
from myntos.core.clock import utc_now
from myntos.core.error_messages_en import localize_text
from myntos.core.i18n import is_english
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg import saldo as saldo_module
from myntos.domain.anlegg.errors import AnleggError
from myntos.domain.arsoppgjor import skattekort
from myntos.domain.arsoppgjor.errors import InvalidFarmTaxCardError
from myntos.domain.ledger import landbruk
from myntos.domain.ledger.errors import SegmentNotEnabledError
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


_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _opt_decimal(raw: Any) -> Decimal | None:
    try:
        parsed = parse_optional_decimal(raw)
    except ValueError as err:
        raise InvalidSkattemeldingImportError("ugyldig beløp") from err
    if parsed is None:
        return None
    quantized = parsed.quantize(Decimal("0.01"))
    return ZERO if quantized == 0 else quantized


def _clean_text_field(value: str | None) -> str | None:
    if value is None:
        return None
    if _CONTROL_CHARS_RE.search(value):
        raise InvalidSkattemeldingImportError("teksten inneholder ugyldige kontrolltegn")
    return value.strip()[:255] or None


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
    business_type: str | None = None,
    regnskapsplikt: str = "fullRegnskapsplikt",
) -> list[dict[str, Any]]:
    valid_types = codes.by_code(code_year, codes.TEMPORARY_DIFFERENCE)
    encoded: list[dict[str, Any]] = []
    for item in items:
        if _CONTROL_CHARS_RE.search(item.type):
            raise InvalidSkattemeldingImportError("teksten inneholder ugyldige kontrolltegn")
        ftype = item.type.strip()
        td_entry = valid_types.get(ftype)
        if td_entry is None:
            raise InvalidSkattemeldingImportError(
                f"Ukjent midlertidig forskjellstype «{ftype}» for {code_year}."
            )
        if td_entry.petroleum_only:
            raise InvalidSkattemeldingImportError(
                f"Midlertidig forskjellstype «{ftype}» gjelder bare petroleumsvirksomhet og "
                "støttes ikke."
            )
        if business_type is not None and not td_entry.allows(
            regnskapsplikt=regnskapsplikt, business_type=business_type
        ):
            raise InvalidSkattemeldingImportError(
                f"Midlertidig forskjellstype «{ftype}» kan ikke brukes av denne selskapsformen."
            )
        regn = _opt_decimal(item.regnskapsmessig)
        skatt = _opt_decimal(item.skattemessig)
        regn_prev = _opt_decimal(item.regnskapsmessig_forrige)
        skatt_prev = _opt_decimal(item.skattemessig_forrige)
        encoded.append(
            {
                "type": ftype,
                "regnskapsmessig": str(regn) if regn is not None else None,
                "skattemessig": str(skatt) if skatt is not None else None,
                "regnskapsmessig_forrige": str(regn_prev) if regn_prev is not None else None,
                "skattemessig_forrige": str(skatt_prev) if skatt_prev is not None else None,
                "beskrivelse": _clean_text_field(item.beskrivelse),
            }
        )
    return encoded


@contextmanager
def populate_existing_scope(db: AsyncSession) -> Iterator[None]:
    """Force ``populate_existing=True`` on ORM SELECTs executed inside this scope.

    With ``expire_on_commit=False``, calling read helpers (``FinancialYear``,
    ``FormueValuation``, ``FarmTaxCard``, ``FixedAsset``, ``FixedAssetOpening``,
    ``CompanyRegisterSnapshot``, etc.) after ``release_db_before_io(db)`` would
    otherwise return stale identity-map state from before the I/O gap.
    """
    sync_session = getattr(db, "sync_session", None)
    if sync_session is None:
        yield
        return

    def _force_populate_existing(orm_execute_state: Any) -> None:
        if orm_execute_state.is_select:
            orm_execute_state.update_execution_options(populate_existing=True)

    event.listen(sync_session, "do_orm_execute", _force_populate_existing)
    try:
        yield
    finally:
        event.remove(sync_session, "do_orm_execute", _force_populate_existing)


async def get_grunnlag_row(
    db: AsyncSession, *, company: Company, year: int
) -> SkattemeldingGrunnlag | None:
    row: SkattemeldingGrunnlag | None = await db.scalar(
        select(SkattemeldingGrunnlag)
        .where(
            SkattemeldingGrunnlag.company_id == company.id,
            SkattemeldingGrunnlag.year == year,
        )
        .execution_options(populate_existing=True)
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
    stmt = (
        select(SkattemeldingGrunnlag)
        .where(
            SkattemeldingGrunnlag.company_id == company.id,
            SkattemeldingGrunnlag.year == year,
        )
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    row = await db.scalar(stmt)
    if row is None:
        try:
            async with db.begin_nested():
                db.add(SkattemeldingGrunnlag(company_id=company.id, year=year))
                await db.flush()
        except IntegrityError:
            pass
        row = await db.scalar(stmt)
        assert row is not None  # noqa: S101

    if set_fremfoert_underskudd:
        parsed_loss = _opt_decimal(fremfoert_underskudd)
        if parsed_loss is not None and parsed_loss < ZERO:
            raise InvalidSkattemeldingImportError(
                "Fremførbart underskudd fra tidligere år kan ikke være negativt."
            )
        row.fremfoert_underskudd = parsed_loss

    if midlertidige_forskjeller is not None:
        business_type = "enkeltpersonforetak" if skatt_service.is_enk(company) else "oevrigSelskap"
        row.midlertidige_forskjeller = _encode_temp_diffs(
            midlertidige_forskjeller,
            code_year=code_year,
            business_type=business_type,
        )

    if set_inngaaende_egenkapital:
        row.inngaaende_egenkapital_overstyring = _opt_decimal(inngaaende_egenkapital_overstyring)

    if source_info is not None:
        row.source_info = dict(source_info)

    row.updated_by_user_id = user_id
    row.updated_at = utc_now()
    await db.flush()
    return row


async def _load_active_asset_accounts(db: AsyncSession, company: Company) -> list[Account]:
    return list(
        await db.scalars(
            select(Account)
            .where(
                Account.company_id == company.id,
                Account.is_active.is_(True),
                Account.account_type == AccountType.EIENDEL,
            )
            .execution_options(populate_existing=True)
        )
    )


def _pick_asset_account_from(accounts: Sequence[Account], saldogruppe: str) -> str | None:
    preferred = _SALDO_DEFAULT_ACCOUNTS.get(saldogruppe, ())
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
    en = is_english()

    business_type = "enkeltpersonforetak" if skatt_service.is_enk(company) else "oevrigSelskap"
    notes = list(imported.notes)
    filtered_temp: list[TemporaryDifferenceInput] = []
    skipped_temp: list[str] = []
    for td in imported.midlertidige_forskjeller:
        td_entry = valid_temp_types.get(td.type)
        if (
            td_entry is not None
            and not td_entry.petroleum_only
            and td_entry.allows(
                regnskapsplikt="fullRegnskapsplikt",
                business_type=business_type,
            )
        ):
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
            f"The following temporary difference types are not allowed in the {code_year} "
            f"code list and were skipped: {', '.join(skipped_temp)}."
            if en
            else "Følgende midlertidige forskjellstyper er ikke tillatt i kodelisten for "
            f"{code_year} og ble hoppet over: {', '.join(skipped_temp)}."
        )

    has_opening_candidates = any(
        item.saldogruppe in anlegg_register.OPENING_GROUPS for item in imported.saldi
    ) or (imported.gevinst_og_tapskonto is not None and imported.gevinst_og_tapskonto != ZERO)
    has_farm_balances = (
        imported.jordbrukskonto_inngaaende is not None
        or imported.toemmerkonto_inngaaende is not None
    )
    if has_opening_candidates or has_farm_balances:
        # Acquire Company FOR NO KEY UPDATE before reading accounts, openings, or farm tax
        # cards so concurrent set_openings / apply_prior_year_import / skattekort.upsert
        # follow the canonical Company -> FixedAsset -> FinancialYear -> child lock order.
        await db.execute(
            select(Company.id).where(Company.id == company.id).with_for_update(key_share=True)
        )

    asset_accounts = (
        await _load_active_asset_accounts(db, company) if has_opening_candidates else []
    )
    opening_rows: list[anlegg_register.OpeningInput] = []
    individual_notes: list[str] = []
    for item in imported.saldi:
        if item.saldogruppe in anlegg_register.OPENING_GROUPS:
            acc_no = _pick_asset_account_from(asset_accounts, item.saldogruppe)
            if acc_no is None:
                notes.append(
                    f"Depreciation pool {item.saldogruppe} ({item.opening_value} NOK) could not "
                    "be added to the fixed asset register because the company has no active "
                    "fixed asset account."
                    if en
                    else f"Saldogruppe {item.saldogruppe} ({item.opening_value} kr) kunne ikke "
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
                f"Pool {item.saldogruppe} ({item.label}: {item.opening_value} NOK)"
                if en
                else f"Saldogruppe {item.saldogruppe} ({item.label}: {item.opening_value} kr)"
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
        with populate_existing_scope(db):
            existing_openings = await anlegg_register.list_openings(db, company=company)
        other_years = sorted({row.year for row in existing_openings if row.year != year})
        if other_years:
            years_text = ", ".join(str(y) for y in other_years)
            notes.append(
                f"Opening depreciation pools for {year} were not overwritten because the fixed "
                f"asset register already has opening balances for {years_text}."
                if en
                else f"Inngående saldogrupper for {year} ble ikke overskrevet fordi "
                f"anleggsregisteret allerede har inngående saldoer for {years_text}."
            )
        else:
            # Preserve unrelated openings already stored for ``year`` keyed on
            # (saldogruppe, building_id) so importing an unlinked group ``j``
            # saldo does not wipe existing per-building group ``j`` openings.
            imported_keys = {(r.saldogruppe, r.building_id) for r in opening_rows}
            preserved_rows = [
                anlegg_register.OpeningInput(
                    saldogruppe=old.saldogruppe,
                    account_number=old.account_number,
                    amount=old.amount,
                    building_id=old.building_id,
                )
                for old in existing_openings
                if (old.saldogruppe, old.building_id) not in imported_keys
            ]
            merged_rows = [*preserved_rows, *opening_rows]
            try:
                async with db.begin_nested():
                    await anlegg_register.set_openings(
                        db,
                        company=company,
                        year=year,
                        rows=merged_rows,
                        created_by_user_id=user_id,
                    )
                saldi_imported = len(opening_rows)
                if en:
                    noun = "opening balance" if saldi_imported == 1 else "opening balances"
                    notes.append(
                        f"Transferred {saldi_imported} {noun} to the fixed asset register "
                        f"for {year}."
                    )
                else:
                    notes.append(
                        f"Overførte {saldi_imported} inngående saldo(er) til anleggsregisteret "
                        f"for {year}."
                    )
            except AnleggError as err:
                notes.append(
                    f"Opening depreciation pools could not be saved to the fixed asset register "
                    f"for {year}: {localize_text(str(err))}"
                    if en
                    else f"Inngående saldogrupper kunne ikke lagres i anleggsregisteret for "
                    f"{year}: {err}"
                )

    if individual_notes:
        notes.append(
            "Individual assets in pools e-i must be registered per asset under Fixed assets "
            "with their opening value: " + "; ".join(individual_notes) + "."
            if en
            else "Enkeltdriftsmidler i gruppe e-i registreres per objekt under Anleggsmidler med "
            "inngående verdi: " + "; ".join(individual_notes) + "."
        )

    farm_imported = 0
    if has_farm_balances:
        joiner = " and " if en else " og "

        def _jk_part() -> str:
            return (
                f"the agricultural equalisation account ({imported.jordbrukskonto_inngaaende} NOK)"
                if en
                else f"jordbrukskonto ({imported.jordbrukskonto_inngaaende} kr)"
            )

        def _tk_part() -> str:
            return (
                f"the timber account ({imported.toemmerkonto_inngaaende} NOK)"
                if en
                else f"tømmerkonto ({imported.toemmerkonto_inngaaende} kr)"
            )

        farm_parts: list[str] = []
        if imported.jordbrukskonto_inngaaende is not None:
            farm_parts.append(_jk_part())
        if imported.toemmerkonto_inngaaende is not None:
            farm_parts.append(_tk_part())
        if skatt_service.is_enk(company) and landbruk.is_enabled(company):
            with populate_existing_scope(db):
                current_card = await skattekort.get_state(db, company=company, year=year)
            jk_in = (
                imported.jordbrukskonto_inngaaende
                if imported.jordbrukskonto_inngaaende is not None
                else current_card.jordbrukskonto.inngaaende_saldo
            )
            jk_over = current_card.jordbrukskonto.overfoert_fra_drift
            jk_can_persist = (
                imported.jordbrukskonto_inngaaende is None
                or year >= skattekort.JORDBRUKSKONTO_FIRST_YEAR
            )
            jk_aktiv = (
                current_card.jordbrukskonto.aktiv
                or (
                    imported.jordbrukskonto_inngaaende is not None
                    and imported.jordbrukskonto_inngaaende != ZERO
                )
                if jk_can_persist
                else current_card.jordbrukskonto.aktiv
            )
            jk_sats: Decimal | None = (
                current_card.jordbrukskonto.valgt_sats if current_card.saved else None
            )
            if jk_aktiv and jk_sats is not None:
                jk_min, jk_max, _ = skattekort.jordbrukskonto_bounds(year, jk_in + jk_over)
                if jk_sats < jk_min or jk_sats > jk_max:
                    jk_sats = None

            tk_in = (
                imported.toemmerkonto_inngaaende
                if imported.toemmerkonto_inngaaende is not None
                else current_card.toemmerkonto.inngaaende_saldo
            )
            tk_over = current_card.toemmerkonto.overfoert_fra_skogbruk
            tk_aktiv = current_card.toemmerkonto.aktiv or (
                imported.toemmerkonto_inngaaende is not None
                and imported.toemmerkonto_inngaaende != ZERO
            )
            tk_sats: Decimal | None = (
                current_card.toemmerkonto.valgt_sats if current_card.saved else None
            )
            if tk_aktiv and tk_sats is not None:
                tk_min, tk_max, _ = skattekort.toemmerkonto_bounds(tk_in + tk_over)
                if tk_sats < tk_min or tk_sats > tk_max:
                    tk_sats = None

            persisted_parts: list[str] = []
            if imported.jordbrukskonto_inngaaende is not None and not jk_can_persist:
                notes.append(
                    f"Opening agricultural equalisation account "
                    f"({imported.jordbrukskonto_inngaaende} NOK) was not saved because "
                    "agricultural equalisation accounts only apply from "
                    f"{skattekort.JORDBRUKSKONTO_FIRST_YEAR}."
                    if en
                    else f"Inngående jordbrukskonto ({imported.jordbrukskonto_inngaaende} kr) "
                    "ble ikke lagret fordi jordbrukskonto først gjelder fra "
                    f"{skattekort.JORDBRUKSKONTO_FIRST_YEAR}."
                )
                jk_in = current_card.jordbrukskonto.inngaaende_saldo
            elif imported.jordbrukskonto_inngaaende is not None:
                persisted_parts.append(_jk_part())
            if imported.toemmerkonto_inngaaende is not None:
                persisted_parts.append(_tk_part())

            if persisted_parts:
                try:
                    async with db.begin_nested():
                        await skattekort.upsert(
                            db,
                            company=company,
                            year=year,
                            data=skattekort.FarmTaxCardInput(
                                driftsenhet=current_card.driftsenhet,
                                kommunenummer=current_card.kommunenummer,
                                jordbrukskonto_aktiv=jk_aktiv,
                                jordbruk_inngaaende_saldo=jk_in,
                                jordbruk_overfoert_fra_drift=jk_over,
                                jordbruk_sats=jk_sats,
                                toemmerkonto_aktiv=tk_aktiv,
                                toemmer_inngaaende_saldo=tk_in,
                                toemmer_overfoert_fra_skogbruk=tk_over,
                                toemmer_sats=tk_sats,
                                jordbruksfradrag_vilkaar_oppfylt=(
                                    current_card.jordbruksfradrag.vilkaar_oppfylt
                                ),
                                jordbruksfradrag_grunnlag_overstyrt=(
                                    current_card.jordbruksfradrag.grunnlag_overstyrt
                                ),
                                ektefelle_andel_prosent=(
                                    current_card.jordbruksfradrag.ektefelle_andel_prosent
                                ),
                            ),
                            updated_by_user_id=user_id,
                        )
                    farm_imported = len(persisted_parts)
                    if en:
                        bal_noun = "opening balance" if farm_imported == 1 else "opening balances"
                        notes.append(
                            f"Transferred {bal_noun} for {joiner.join(persisted_parts)} "
                            f"to the farm tax card for {year}."
                        )
                    else:
                        notes.append(
                            f"Overførte inngående saldo for {joiner.join(persisted_parts)} "
                            f"til landbrukets skattekort for {year}."
                        )
                except (InvalidFarmTaxCardError, SegmentNotEnabledError) as err:
                    if en:
                        bal_noun = (
                            "Opening balance" if len(persisted_parts) == 1 else "Opening balances"
                        )
                        notes.append(
                            f"{bal_noun} for {joiner.join(persisted_parts)} could not be saved "
                            f"automatically to the tax card: {localize_text(str(err))}"
                        )
                    else:
                        notes.append(
                            f"Inngående saldo for {joiner.join(persisted_parts)} kunne ikke "
                            f"lagres automatisk på skattekortet: {err}"
                        )
        elif en:
            bal_phrase = "an opening balance" if len(farm_parts) == 1 else "opening balances"
            pronoun = "it" if len(farm_parts) == 1 else "them"
            notes.append(
                f"The file contained {bal_phrase} for {joiner.join(farm_parts)}. "
                f"Register {pronoun} manually under Agriculture (tax card) once the "
                "agriculture add-on is enabled for a sole proprietorship."
            )
        else:
            notes.append(
                f"Filen inneholdt inngående saldo for {joiner.join(farm_parts)}. "
                "Registrer denne manuelt under Landbruk (skattekort) når landbrukstillegget "
                "er slått på for et enkeltpersonforetak."
            )

    source_info = {
        "source": imported.source,
        "source_year": imported.source_year,
        "imported_at": utc_now().isoformat(),
        "saldi_imported": saldi_imported,
        "temp_diffs_imported": len(filtered_temp),
        "farm_accounts_imported": farm_imported,
    }

    row = await upsert_grunnlag(
        db,
        company=company,
        year=year,
        user_id=user_id,
        fremfoert_underskudd=imported.fremfoert_underskudd,
        set_fremfoert_underskudd=imported.fremfoert_underskudd is not None,
        midlertidige_forskjeller=filtered_temp if filtered_temp else None,
        inngaaende_egenkapital_overstyring=imported.inngaaende_egenkapital,
        set_inngaaende_egenkapital=imported.inngaaende_egenkapital is not None,
        source_info=source_info,
    )
    return row, notes, saldi_imported
