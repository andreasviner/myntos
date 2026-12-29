"""Reader and artifact restorer for portable ``regnskap-dump`` v1.0 ZIP archives.

Reads accounting dumps exported by **Kronel** (``source_program="kronel"``) or
**Myntos** (``source_program="myntos"``) without requiring SAF-T Financial XML:

1. :func:`inspect_regnskap_dump_zip` peeks only ``manifest.json`` so auto-detection
   and intake classify multi-hundred-MB archives in milliseconds.
2. :func:`extract_ledger_bundle` pulls only the lightweight JSON tables
   (``manifest.json`` and ``data/*.json``) into the working store's ``READ`` copy
   while the full ZIP stays as ``FileKind.EXPORT``.
3. :func:`parse_regnskap_dump_zip` converts the structured JSON into one
   :class:`~myntos.saft.reader.SaftEntries` per contiguous financial year so the
   books go through Myntos's single atomic review and posting engine
   (:mod:`myntos.saft.move`).
4. :func:`restore_dump_artifacts` runs once the vouchers are committed: it
   attaches every original bilag PDF and image directly onto its imported
   voucher in :class:`~myntos.domain.bilag.models.Attachment`, restores § 5-12
   explanations and products idempotently, and archives the remaining files
   (invoice PDFs, reports, bank files, payslips, filings) into
   :class:`~myntos.saft.models.ImportedDocument`.
"""

from __future__ import annotations

import hashlib
import io
import logging
import zipfile
from datetime import date
from decimal import Decimal
from typing import Any

from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import ORE, ZERO, clean_orgnr, parse_date
from myntos.saft.formats.regnskap_dump_common import (
    _ASCII_SIGNED_INT_RE,
    _FX_QUANT,
    _MAX_EXCHANGE_RATE,
    _MAX_FISCAL_YEAR,
    _MAX_YEAR_SPAN,
    _MIN_FISCAL_YEAR,
)
from myntos.saft.formats.regnskap_dump_common import _BATCH as _BATCH
from myntos.saft.formats.regnskap_dump_common import DUMP_FORMAT as DUMP_FORMAT
from myntos.saft.formats.regnskap_dump_common import MAX_JSON_BYTES as MAX_JSON_BYTES
from myntos.saft.formats.regnskap_dump_common import MAX_MANIFEST_BYTES as MAX_MANIFEST_BYTES
from myntos.saft.formats.regnskap_dump_common import DumpManifest as DumpManifest
from myntos.saft.formats.regnskap_dump_common import DumpSource as DumpSource
from myntos.saft.formats.regnskap_dump_common import Progress as Progress
from myntos.saft.formats.regnskap_dump_common import (
    _expected_source_document_id as _expected_source_document_id,
)
from myntos.saft.formats.regnskap_dump_common import _index_members as _index_members
from myntos.saft.formats.regnskap_dump_common import _norm_member as _norm_member
from myntos.saft.formats.regnskap_dump_common import _parse_dec as _parse_dec
from myntos.saft.formats.regnskap_dump_common import _parse_opt_dec as _parse_opt_dec
from myntos.saft.formats.regnskap_dump_common import _parse_strict_dec as _parse_strict_dec
from myntos.saft.formats.regnskap_dump_common import _parse_valid_year as _parse_valid_year
from myntos.saft.formats.regnskap_dump_common import _read_json_member as _read_json_member
from myntos.saft.formats.regnskap_dump_common import _safe_int as _safe_int
from myntos.saft.formats.regnskap_dump_common import _short_tx_id as _short_tx_id
from myntos.saft.formats.regnskap_dump_common import _sorted_vouchers as _sorted_vouchers
from myntos.saft.formats.regnskap_dump_common import extract_ledger_bundle as extract_ledger_bundle
from myntos.saft.formats.regnskap_dump_common import (
    inspect_regnskap_dump_zip as inspect_regnskap_dump_zip,
)
from myntos.saft.formats.regnskap_dump_common import is_regnskap_dump_zip as is_regnskap_dump_zip
from myntos.saft.reader import (
    AnalysisRecord,
    PartyKind,
    PartyRecord,
    SaftBalances,
    SaftEntries,
    SourceAccount,
    SourceAnalysis,
    SourceLine,
    SourceParty,
    SourceTax,
    SourceTransaction,
)

logger = logging.getLogger(__name__)

_DIM_TYPE_META: dict[str, tuple[str, str]] = {
    "avdeling": ("AVD", "Avdeling"),
    "prosjekt": ("PRJ", "Prosjekt"),
    "driftsgren": ("DRG", "Driftsgren"),
    "produkt": ("PRD", "Produkt"),
}


def _party_kind(raw: str | None) -> PartyKind | None:
    if not raw:
        return None
    low = raw.strip().lower()
    if low in {"customer", "kunde"}:
        return "kunde"
    if low in {"supplier", "leverandor"}:
        return "leverandor"
    return None


def _party_id(p_raw: dict[str, Any]) -> str:
    num = str(p_raw.get("party_number") or p_raw.get("party_key") or "").strip()
    if not num:
        num = hashlib.sha256(str(p_raw.get("name") or "").encode("utf-8")).hexdigest()[:8]
    return num[:64]


def _check_expected_source(manifest: DumpManifest, expected_source: DumpSource | None) -> None:
    if expected_source is None or manifest.source_program == expected_source:
        return
    if expected_source == "kronel":
        raise InvalidSaftFileError(
            "filen er en Myntos-dump, ikke en Kronel-dump. "
            "Bruk «Automatisk gjenkjenning» eller velg «Myntos regnskapsdump (ZIP)» "
            "under Eksportformat i stedet"
        )
    raise InvalidSaftFileError(
        "filen er en Kronel-dump, ikke en Myntos-dump. "
        "Bruk «Automatisk gjenkjenning» eller velg «Kronel regnskapsdump (ZIP)» "
        "under Eksportformat i stedet"
    )


def parse_regnskap_dump_zip(
    raw: bytes,
    *,
    company_orgnr: str,
    company_name: str,
    expected_source: DumpSource | None = None,
) -> list[SaftEntries]:
    """Parse a portable ``regnskap-dump`` v1.0 ZIP into one :class:`SaftEntries` per year."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as error:
        raise InvalidSaftFileError(
            "regnskapsdumpen kan ikke åpnes som ZIP. Last den ned på nytt"
        ) from error

    with archive:
        manifest = inspect_regnskap_dump_zip(archive)
        if manifest is None:
            raise InvalidSaftFileError(
                "filen er ikke en gyldig regnskapsdump "
                "(mangler manifest.json eller data/bilag.json)"
            )
        _check_expected_source(manifest, expected_source)

        members = _index_members(archive)
        manifest_raw = _read_json_member(
            archive, members, "manifest.json", max_bytes=MAX_MANIFEST_BYTES
        )
        if isinstance(manifest_raw, dict) and isinstance(manifest_raw.get("fiscal_years"), list):
            for raw_yr in manifest_raw["fiscal_years"]:
                if isinstance(raw_yr, bool):
                    continue
                if isinstance(raw_yr, int) or (
                    isinstance(raw_yr, str) and _ASCII_SIGNED_INT_RE.fullmatch(raw_yr.strip())
                ):
                    _parse_valid_year(raw_yr)

        def _read_optional_table(path: str, expected_type: type[Any]) -> Any:
            if path not in members:
                return expected_type()
            loaded = _read_json_member(archive, members, path)
            if not isinstance(loaded, expected_type):
                raise InvalidSaftFileError(f"{path} i regnskapsdumpen er ugyldig")
            return loaded

        company_data = _read_optional_table("data/selskap.json", dict)
        accounts_data = _read_optional_table("data/kontoplan.json", list)
        dims_data = _read_optional_table("data/dimensjoner.json", list)
        parties_data = _read_optional_table("data/parter.json", list)
        vouchers_data = _read_json_member(archive, members, "data/bilag.json")
        if not isinstance(vouchers_data, list):
            raise InvalidSaftFileError("data/bilag.json i regnskapsdumpen er ugyldig")

        # Never substitute the target company's orgnr when the manifest omits one:
        # opening_import.check_company and restore_dump_artifacts must enforce the
        # exact same company-isolation check before review/commit.
        _ = company_orgnr
        eff_orgnr = manifest.company_orgnr
        eff_name = manifest.company_name or company_name

        # Bank accounts from selskap.json
        bank_nums: list[str] = []
        raw_banks = company_data.get("bank_accounts") if isinstance(company_data, dict) else []
        if isinstance(raw_banks, list):
            for ba in raw_banks:
                if not isinstance(ba, dict):
                    continue
                digits = "".join(
                    ch
                    for ch in str(ba.get("account_number") or "")
                    if ch.isascii() and ch.isdigit()
                )
                if len(digits) == 11 and digits not in bank_nums:
                    bank_nums.append(digits)

        # Register of parties keyed by party_key + fallback by kind
        party_records: list[PartyRecord] = []
        party_key_lookup: dict[str, tuple[PartyKind, str]] = {}
        party_key_by_kind: dict[tuple[str, PartyKind], str] = {}
        stored_party_ob: dict[tuple[int, PartyKind, str, str], Decimal] = {}
        seen_party_ids: set[tuple[PartyKind, str]] = set()
        if isinstance(parties_data, list):
            for p_raw in parties_data:
                if not isinstance(p_raw, dict):
                    continue
                pname = str(p_raw.get("name") or "").strip()
                if not pname:
                    continue
                raw_ptype = str(p_raw.get("party_type") or "customer").strip().lower()
                kinds: list[PartyKind] = (
                    ["kunde", "leverandor"]
                    if raw_ptype in {"both", "begge"}
                    else [_party_kind(raw_ptype) or "kunde"]
                )
                pkey = str(p_raw.get("party_key") or "").strip()
                p_orgnr = clean_orgnr(str(p_raw.get("orgnr") or ""))
                addr = str(p_raw.get("address") or "").strip() or None
                postal = str(p_raw.get("postal_code") or "").strip() or None
                city = str(p_raw.get("city") or "").strip() or None
                bal_acct = str(p_raw.get("balance_account") or "").strip()[:32]
                p_obs = p_raw.get("opening_balances")
                pid = _party_id(p_raw)
                for kind in kinds:
                    if (kind, pid) not in seen_party_ids:
                        seen_party_ids.add((kind, pid))
                        party_records.append(
                            PartyRecord(
                                kind=kind,
                                party_id=pid,
                                name=pname[:255],
                                orgnr=p_orgnr,
                                address_line=addr,
                                postal_code=postal,
                                city=city,
                            )
                        )
                    if pkey:
                        party_key_by_kind[(pkey, kind)] = pid
                        party_key_lookup.setdefault(pkey, (kind, pid))
                if isinstance(p_obs, dict):
                    ob_kind: PartyKind | None
                    if len(kinds) == 1:
                        ob_kind = kinds[0]
                    elif bal_acct.startswith("15"):
                        ob_kind = "kunde"
                    elif bal_acct.startswith("24"):
                        ob_kind = "leverandor"
                    else:
                        ob_kind = None
                    eff_bal_acct = bal_acct or (
                        ("1500" if ob_kind == "kunde" else "2400") if ob_kind is not None else ""
                    )
                    for yr_s, val_raw in p_obs.items():
                        yr_int = _parse_valid_year(yr_s)
                        ob_val = _parse_strict_dec(val_raw)
                        if ob_kind is not None and ob_val != ZERO:
                            stored_party_ob[(yr_int, ob_kind, pid, eff_bal_acct)] = ob_val

        # Dimensions table
        analysis_records: dict[tuple[str, str], AnalysisRecord] = {}
        if isinstance(dims_data, list):
            for dim in dims_data:
                if not isinstance(dim, dict):
                    continue
                dkind = str(dim.get("kind") or "avdeling").strip().lower()
                type_code, type_desc = _DIM_TYPE_META.get(dkind, ("AVD", "Avdeling"))
                code = str(dim.get("code") or "").strip()[:64]
                if not code:
                    continue
                dname = str(dim.get("name") or code).strip()[:255]
                analysis_records[(type_code, code)] = AnalysisRecord(
                    analysis_type=type_code,
                    type_description=type_desc,
                    analysis_id=code,
                    description=dname,
                )

        # Accounts metadata and stored opening balances
        account_meta: dict[str, tuple[str, str | None, str | None]] = {}
        stored_account_ob: dict[tuple[int, str], Decimal] = {}
        if isinstance(accounts_data, list):
            for acc in accounts_data:
                if not isinstance(acc, dict):
                    continue
                anum = str(acc.get("number") or "").strip()[:32]
                if not anum:
                    continue
                aname = str(acc.get("name") or f"Konto {anum}").strip()[:255]
                gcat = str(acc.get("grouping_category") or "").strip() or None
                gcode = str(acc.get("grouping_code") or "").strip() or None
                if gcat == "NA" or gcode == "NA":
                    gcat, gcode = None, None
                account_meta[anum] = (aname, gcat, gcode)
                obs = acc.get("opening_balances")
                if isinstance(obs, dict):
                    for yr_s, val_raw in obs.items():
                        yr_int = _parse_valid_year(yr_s)
                        ob_val = _parse_strict_dec(val_raw)
                        if ob_val != ZERO:
                            stored_account_ob[(yr_int, anum)] = ob_val

        # Group vouchers by year, separating IB vouchers from movement vouchers
        sorted_v = _sorted_vouchers(vouchers_data)
        years_present: set[int] = set(manifest.fiscal_years)
        ib_vouchers_by_year: dict[int, list[dict[str, Any]]] = {}
        move_vouchers_by_year: dict[int, list[dict[str, Any]]] = {}

        for v in sorted_v:
            raw_p_date = str(v.get("posting_date") or "").strip()
            raw_v_date = str(v.get("voucher_date") or "").strip()
            v_date = parse_date(raw_p_date or raw_v_date)
            if v_date is None:
                raise InvalidSaftFileError("regnskapsdumpen har ugyldig dato på et bilag")
            if raw_p_date and parse_date(raw_p_date) is None:
                raise InvalidSaftFileError("regnskapsdumpen har ugyldig dato på et bilag")
            if raw_v_date and parse_date(raw_v_date) is None:
                raise InvalidSaftFileError("regnskapsdumpen har ugyldig dato på et bilag")
            raw_fy_val = v.get("fiscal_year")
            if raw_fy_val is not None and str(raw_fy_val).strip() != "":
                fy = _parse_valid_year(raw_fy_val)
            else:
                fy = v_date.year
            years_present.add(fy)
            j_code = str(v.get("journal_code") or "DIV").strip().upper()
            if j_code == "IB":
                ib_vouchers_by_year.setdefault(fy, []).append(v)
            else:
                move_vouchers_by_year.setdefault(fy, []).append(v)

        for yr, _ in stored_account_ob:
            years_present.add(yr)
        for yr, _, _, _ in stored_party_ob:
            years_present.add(yr)

        if not years_present:
            raise InvalidSaftFileError(
                "regnskapsdumpen inneholder ingen bilag eller regnskapsår å lese inn"
            )

        min_year = min(years_present)
        max_year = max(years_present)
        if not (_MIN_FISCAL_YEAR <= min_year <= max_year <= _MAX_FISCAL_YEAR):
            raise InvalidSaftFileError("regnskapsdumpen inneholder ugyldig regnskapsår")
        if max_year - min_year + 1 > _MAX_YEAR_SPAN:
            raise InvalidSaftFileError(
                f"regnskapsdumpen spenner over for mange år (maks {_MAX_YEAR_SPAN} år)"
            )
        contiguous_years = list(range(min_year, max_year + 1))

        def _resolve_line_party(ln: dict[str, Any], anum: str) -> tuple[PartyKind, str] | None:
            l_pkey = str(ln.get("party_key") or "").strip()
            if not l_pkey:
                return None
            hint_kind = _party_kind(ln.get("party_type"))
            if hint_kind is not None and (l_pkey, hint_kind) in party_key_by_kind:
                return hint_kind, party_key_by_kind[(l_pkey, hint_kind)]
            if anum.startswith("15") and (l_pkey, "kunde") in party_key_by_kind:
                return "kunde", party_key_by_kind[(l_pkey, "kunde")]
            if anum.startswith("24") and (l_pkey, "leverandor") in party_key_by_kind:
                return "leverandor", party_key_by_kind[(l_pkey, "leverandor")]
            if l_pkey in party_key_lookup:
                return party_key_lookup[l_pkey]
            return None

        def _load_year_ib_vouchers(
            target_year: int,
        ) -> tuple[dict[str, Decimal], dict[tuple[PartyKind, str, str], Decimal]]:
            acc_ob: dict[str, Decimal] = {}
            party_ob: dict[tuple[PartyKind, str, str], Decimal] = {}
            for ib_v in ib_vouchers_by_year.get(target_year, []):
                ib_lines = ib_v.get("lines")
                if ib_lines is None:
                    continue
                if not isinstance(ib_lines, list):
                    raise InvalidSaftFileError("data/bilag.json i regnskapsdumpen er ugyldig")
                for ln in ib_lines:
                    if not isinstance(ln, dict):
                        continue
                    anum = str(ln.get("account_number") or "").strip()[:32]
                    if not anum:
                        continue
                    net = _parse_strict_dec(ln.get("debit")) - _parse_strict_dec(ln.get("credit"))
                    if net == ZERO:
                        continue
                    acc_ob[anum] = acc_ob.get(anum, ZERO) + net
                    if anum not in account_meta:
                        account_meta[anum] = (
                            str(ln.get("account_name") or f"Konto {anum}").strip()[:255],
                            None,
                            None,
                        )
                    resolved_party = _resolve_line_party(ln, anum)
                    if resolved_party is not None:
                        pk, pid = resolved_party
                        party_ob[(pk, pid, anum)] = party_ob.get((pk, pid, anum), ZERO) + net
            return acc_ob, party_ob

        # Earliest year's opening balance: prefer authoritative stored OB from
        # kontoplan.json / parter.json whenever present for min_year, because a
        # single-year dump's IB vouchers may be a cancelling pair (net 0) or a
        # partial adjustment delta on top of carried-forward balances. Fall back
        # to min_year IB vouchers when no stored OB was exported.
        stored_min_acc: dict[str, Decimal] = {}
        for (yr, anum), val in stored_account_ob.items():
            if yr == min_year:
                stored_min_acc[anum] = stored_min_acc.get(anum, ZERO) + val
        stored_min_party: dict[tuple[PartyKind, str, str], Decimal] = {}
        for (yr, pk, pid, anum), val in stored_party_ob.items():
            if yr == min_year:
                stored_min_party[(pk, pid, anum)] = (
                    stored_min_party.get((pk, pid, anum), ZERO) + val
                )

        ib_min_acc: dict[str, Decimal] = {}
        ib_min_party: dict[tuple[PartyKind, str, str], Decimal] = {}
        if min_year in ib_vouchers_by_year:
            ib_min_acc, ib_min_party = _load_year_ib_vouchers(min_year)

        has_stored_min_acc = any(val != ZERO for val in stored_min_acc.values())
        has_stored_min_party = any(val != ZERO for val in stored_min_party.values())

        earliest_acc_opening: dict[str, Decimal] = (
            stored_min_acc if has_stored_min_acc else ib_min_acc
        )
        if has_stored_min_party:
            earliest_party_opening: dict[tuple[PartyKind, str, str], Decimal] = stored_min_party
        elif has_stored_min_acc and manifest.source_program == "myntos":
            # Myntos exports derive GL and party opening balances together in
            # kontoplan.json and parter.json; when GL stored OB is present for
            # min_year and parter.json has no party OB for min_year, party
            # opening balances are zero rather than partial IB voucher deltas.
            earliest_party_opening = {}
        else:
            earliest_party_opening = ib_min_party

        # Build SaftEntries for each year in the contiguous span
        running_acc_balance: dict[str, Decimal] = dict(earliest_acc_opening)
        running_party_balance: dict[tuple[PartyKind, str, str], Decimal] = dict(
            earliest_party_opening
        )
        results: list[SaftEntries] = []
        tax_codes_seen: dict[str, str] = {}

        for fy in contiguous_years:
            if fy > min_year:
                # Profit & loss accounts (classes 3-8) open at zero each financial year.
                # Carry prior balance-sheet accounts forward, roll any undisposed P&L
                # onto 2050, and add net Year fy IB voucher deltas on top (matching
                # dump_export.opening.derive_dump_openings and saft.service.load so a
                # reversed Year 2+ IB voucher pair nets to zero instead of wiping
                # carried-forward balances).
                undisposed_pl = ZERO
                for anum in list(running_acc_balance):
                    if anum[:1] not in ("1", "2"):
                        undisposed_pl += running_acc_balance[anum]
                        running_acc_balance[anum] = ZERO
                for pkey_tuple in list(running_party_balance):
                    if pkey_tuple[2][:1] not in ("1", "2"):
                        running_party_balance[pkey_tuple] = ZERO
                if undisposed_pl != ZERO:
                    running_acc_balance["2050"] = (
                        running_acc_balance.get("2050", ZERO) + undisposed_pl
                    )
                    if "2050" not in account_meta:
                        account_meta["2050"] = ("Annen egenkapital", None, None)
                if fy in ib_vouchers_by_year:
                    year_ib_acc, year_ib_parties = _load_year_ib_vouchers(fy)
                    for anum, delta in year_ib_acc.items():
                        if anum[:1] not in ("1", "2"):
                            running_acc_balance["2050"] = (
                                running_acc_balance.get("2050", ZERO) + delta
                            )
                            if "2050" not in account_meta:
                                account_meta["2050"] = ("Annen egenkapital", None, None)
                        else:
                            running_acc_balance[anum] = running_acc_balance.get(anum, ZERO) + delta
                    for pkey_tuple, delta in year_ib_parties.items():
                        running_party_balance[pkey_tuple] = (
                            running_party_balance.get(pkey_tuple, ZERO) + delta
                        )
                if not any(running_acc_balance.values()):
                    for (yr, anum), val in stored_account_ob.items():
                        if yr == fy:
                            running_acc_balance[anum] = running_acc_balance.get(anum, ZERO) + val
                    for (yr, pk, pid, anum), val in stored_party_ob.items():
                        if yr == fy:
                            running_party_balance[(pk, pid, anum)] = (
                                running_party_balance.get((pk, pid, anum), ZERO) + val
                            )
            year_vouchers = move_vouchers_by_year.get(fy, [])
            used_tx_ids: set[str] = set()
            source_txs: list[SourceTransaction] = []
            year_acc_opening = dict(running_acc_balance)
            year_party_opening = dict(running_party_balance)
            last_tx_date: date | None = None

            for seq, v in enumerate(year_vouchers, start=1):
                v_date = parse_date(str(v.get("voucher_date") or v.get("posting_date") or ""))
                p_date = parse_date(str(v.get("posting_date") or v.get("voucher_date") or ""))
                eff_date = p_date or v_date
                if eff_date is None:
                    raise InvalidSaftFileError("regnskapsdumpen har ugyldig dato på et bilag")
                if last_tx_date is None or eff_date > last_tx_date:
                    last_tx_date = eff_date

                vkey = str(v.get("voucher_key") or f"{fy}-{seq}")
                tx_id = _short_tx_id(vkey, fy, seq, used_tx_ids)
                j_code = str(v.get("journal_code") or "DIV").strip().upper()
                v_desc = str(v.get("description") or f"Bilag {vkey}").strip()[:255]
                v_type = str(v.get("voucher_type") or "").strip() or None

                src_lines: list[SourceLine] = []
                voucher_acc_deltas: dict[str, Decimal] = {}
                voucher_party_deltas: dict[tuple[PartyKind, str, str], Decimal] = {}
                raw_lines = v.get("lines")
                if raw_lines is None:
                    raw_lines = []
                elif not isinstance(raw_lines, list):
                    raise InvalidSaftFileError("data/bilag.json i regnskapsdumpen er ugyldig")
                for idx, ln in enumerate(raw_lines, start=1):
                    if not isinstance(ln, dict):
                        continue
                    anum = str(ln.get("account_number") or "").strip()[:32]
                    if not anum:
                        continue
                    if anum not in account_meta:
                        account_meta[anum] = (
                            str(ln.get("account_name") or f"Konto {anum}").strip()[:255],
                            None,
                            None,
                        )
                    deb = _parse_strict_dec(ln.get("debit"))
                    cred = _parse_strict_dec(ln.get("credit"))
                    amt = deb - cred
                    if amt == ZERO:
                        continue

                    voucher_acc_deltas[anum] = voucher_acc_deltas.get(anum, ZERO) + amt

                    # Party resolution
                    resolved_party = _resolve_line_party(ln, anum)
                    p_kind: PartyKind | None = resolved_party[0] if resolved_party else None
                    p_id: str | None = resolved_party[1] if resolved_party else None
                    if p_kind is not None and p_id is not None:
                        voucher_party_deltas[(p_kind, p_id, anum)] = (
                            voucher_party_deltas.get((p_kind, p_id, anum), ZERO) + amt
                        )

                    # VAT on non-VAT basis lines only
                    taxes: list[SourceTax] = []
                    vat_code = str(ln.get("vat_code") or "").strip()
                    is_vat_line = bool(ln.get("is_vat_line", False))
                    if vat_code and not is_vat_line:
                        tax_codes_seen[vat_code] = vat_code
                        vat_rate = _parse_opt_dec(ln.get("vat_rate")) or ZERO
                        vat_basis = _parse_strict_dec(ln.get("vat_basis"), default=abs(amt))
                        v_deb = _parse_strict_dec(ln.get("vat_debit"))
                        v_cred = _parse_strict_dec(ln.get("vat_credit"))
                        if v_deb != ZERO or v_cred != ZERO:
                            # Normalize signed debit/credit VAT so negative reversal VAT
                            # moves onto the opposite side rather than flipping sign via abs().
                            net_vat = v_deb - v_cred
                            out_deb = max(ZERO, net_vat)
                            out_cred = max(ZERO, -net_vat)
                        else:
                            v_amt = _parse_strict_dec(ln.get("vat_amount"))
                            if v_amt > ZERO:
                                out_deb = v_amt if amt > ZERO else ZERO
                                out_cred = ZERO if amt > ZERO else v_amt
                            elif v_amt < ZERO:
                                # Negative reversal VAT opposes the line's direction.
                                out_deb = -v_amt if amt < ZERO else ZERO
                                out_cred = ZERO if amt < ZERO else -v_amt
                            else:
                                out_deb = ZERO
                                out_cred = ZERO
                        # Preserve specification prefix when Myntos exported vat_specification
                        spec = str(ln.get("vat_specification") or "").strip()
                        effective_code = vat_code
                        if spec == "uttak":
                            effective_code = f"UTTAK-{vat_code}"
                            tax_codes_seen[effective_code] = vat_code
                        elif spec == "tapPåKrav":
                            effective_code = f"TAP-{vat_code}"
                            tax_codes_seen[effective_code] = vat_code
                        elif spec == "justering":
                            effective_code = f"JUST-{vat_code}"
                            tax_codes_seen[effective_code] = vat_code
                        elif spec == "tilbakeføringAvInngåendeMerverdiavgift":
                            effective_code = f"TILB-{vat_code}"
                            tax_codes_seen[effective_code] = vat_code

                        taxes.append(
                            SourceTax(
                                code=effective_code,
                                percentage=vat_rate,
                                base=abs(vat_basis),
                                debit_tax=out_deb,
                                credit_tax=out_cred,
                            )
                        )

                    # Dimensions
                    line_analyses: list[SourceAnalysis] = []
                    raw_dims = ln.get("dimensions")
                    for dim in raw_dims if isinstance(raw_dims, list) else ():
                        if not isinstance(dim, dict):
                            continue
                        dkind = str(dim.get("kind") or "avdeling").strip().lower()
                        dcode = str(dim.get("code") or "").strip()[:64]
                        if not dcode:
                            continue
                        type_code, type_desc = _DIM_TYPE_META.get(dkind, ("AVD", "Avdeling"))
                        if (type_code, dcode) not in analysis_records:
                            analysis_records[(type_code, dcode)] = AnalysisRecord(
                                analysis_type=type_code,
                                type_description=type_desc,
                                analysis_id=dcode,
                                description=str(dim.get("name") or dcode).strip()[:255],
                            )
                        line_analyses.append(
                            SourceAnalysis(
                                analysis_type=type_code,
                                analysis_id=dcode,
                                amount=abs(amt),
                            )
                        )

                    raw_cur = str(ln.get("currency_code") or "NOK").strip().upper()
                    cur_code = (
                        raw_cur
                        if len(raw_cur) == 3 and raw_cur.isascii() and raw_cur.isalpha()
                        else "NOK"
                    )
                    cur_amt = _parse_opt_dec(ln.get("currency_amount"))
                    fx_rate = _parse_opt_dec(ln.get("exchange_rate"))
                    if cur_code == "NOK":
                        cur_code_opt = None
                        cur_amt = None
                        fx_rate = None
                    else:
                        cur_code_opt = cur_code
                        cur_amt = abs(cur_amt.quantize(ORE)) if cur_amt is not None else None
                        fx_rate = (
                            fx_rate.quantize(_FX_QUANT)
                            if fx_rate is not None and ZERO < fx_rate < _MAX_EXCHANGE_RATE
                            else None
                        )

                    src_lines.append(
                        SourceLine(
                            record_id=str(ln.get("line_number") or idx),
                            account_id=anum,
                            description=str(ln.get("description") or v_desc).strip()[:255],
                            amount=amt,
                            on=eff_date,
                            party_kind=p_kind,
                            party_id=p_id,
                            taxes=tuple(taxes),
                            currency_code=cur_code_opt,
                            currency_amount=cur_amt,
                            exchange_rate=fx_rate,
                            analysis=tuple(line_analyses),
                        )
                    )

                if src_lines:
                    # Pass every non-empty voucher (including single-line or unbalanced
                    # ones) to the planner so bilag_i_ubalanse blocks instead of silently
                    # dropping corrupt vouchers.
                    if len(src_lines) >= 2 and sum((x.amount for x in src_lines), ZERO) == ZERO:
                        for anum_key, delta in voucher_acc_deltas.items():
                            running_acc_balance[anum_key] = (
                                running_acc_balance.get(anum_key, ZERO) + delta
                            )
                        for party_key, delta in voucher_party_deltas.items():
                            running_party_balance[party_key] = (
                                running_party_balance.get(party_key, ZERO) + delta
                            )
                    source_txs.append(
                        SourceTransaction(
                            transaction_id=tx_id,
                            period_year=fy,
                            on=v_date or eff_date,
                            posted_on=eff_date,
                            description=v_desc,
                            voucher_type=v_type,
                            lines=tuple(src_lines),
                            journal_id=j_code,
                        )
                    )

            # Build SourceAccount & SourceParty snapshots for this year
            src_accounts = tuple(
                SourceAccount(
                    account_id=anum,
                    description=desc,
                    grouping_category=gcat,
                    grouping_code=gcode,
                    opening=year_acc_opening.get(anum, ZERO),
                    closing=running_acc_balance.get(anum, ZERO),
                )
                for anum, (desc, gcat, gcode) in sorted(account_meta.items())
            )
            party_by_id_map = {(pr.kind, pr.party_id): pr for pr in party_records}
            all_party_acc_keys = set(year_party_opening.keys()) | set(running_party_balance.keys())
            src_parties: list[SourceParty] = []
            for p_kind, p_id, anum in sorted(all_party_acc_keys):
                op = year_party_opening.get((p_kind, p_id, anum), ZERO)
                cl = running_party_balance.get((p_kind, p_id, anum), ZERO)
                if op == ZERO and cl == ZERO:
                    continue
                pr = party_by_id_map.get((p_kind, p_id))
                src_parties.append(
                    SourceParty(
                        kind=p_kind,
                        party_id=p_id,
                        name=pr.name if pr else p_id,
                        orgnr=pr.orgnr if pr else None,
                        account_id=anum,
                        opening=op,
                        closing=cl,
                        address_line=pr.address_line if pr else None,
                        postal_code=pr.postal_code if pr else None,
                        city=pr.city if pr else None,
                    )
                )

            year_end = (
                date(fy, 12, 31)
                if fy < max_year or last_tx_date is None
                else max(last_tx_date, date(fy, 1, 1))
            )
            balances = SaftBalances(
                audit_file_version=f"regnskap-dump-{manifest.format_version}",
                software=manifest.source_program_name,
                software_id=manifest.source_program_name,
                orgnr=eff_orgnr,
                company_name=eff_name,
                start=date(fy, 1, 1),
                end=year_end,
                bank_accounts=tuple(bank_nums),
                accounts=src_accounts,
                parties=tuple(src_parties),
                register=tuple(party_records),
                tax_codes=dict(tax_codes_seen) if tax_codes_seen else None,
                analysis=tuple(analysis_records.values()),
            )
            results.append(SaftEntries(balances=balances, transactions=tuple(source_txs)))

        return results
