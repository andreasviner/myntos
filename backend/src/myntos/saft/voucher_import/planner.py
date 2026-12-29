"""Pre-posting planning, validation, and findings generation for SAF-T voucher import."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.arsoppgjor import opening
from myntos.domain.arsoppgjor.findings import Finding, feil, merknad
from myntos.domain.ledger import landbruk
from myntos.domain.ledger.chart import (
    IMPORT_JOURNAL_ID,
    IMPORT_VOUCHER_TYPE,
    INPUT_VAT_ACCOUNT,
    OPENING_JOURNAL_ID,
    OUTPUT_VAT_ACCOUNT,
    SETTLEMENT_VOUCHER_TYPE,
)
from myntos.domain.ledger.models import (
    Company,
    FinancialYear,
    Journal,
    Party,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.saft.errors import SaftWrongYearError
from myntos.saft.formats.common import format_day_nb as _day
from myntos.saft.mapping import (
    AccountMappingChoice,
    load_company_mappings,
    locked_reason_for,
)
from myntos.saft.opening_import import (
    PartyToAdd,
    chart_of,
    check_company,
    folds_into_vat_settlement,
    match_party,
    party_to_add,
    propose_accounts,
    target_account,
)
from myntos.saft.reader import PartyKind, PartyRecord, SaftEntries, SourceAccount
from myntos.saft.voucher_import.dimensions import (
    _company_dimensions,
    _Dimensions,
    _journal,
    account_map,
)
from myntos.saft.voucher_import.types import (
    _FARM_ACCOUNT,
    _NAMED,
    _RATE,
    _SILENT_CODES,
    VAT_SETTLEMENT_ACCOUNT,
    ZERO,
    ImportSource,
    MonthCount,
    PlannedLine,
    PlannedVoucher,
    VoucherImport,
    _document,
    _record_id,
    _settles_vat,
    _shared,
    parts_by_date,
    voucher_number,
)
from myntos.saft.voucher_import.vat import (
    is_placeholder_tax_code,
    resolve_tax_code,
    vat_as_kept,
    vat_home,
    vat_parts,
)


async def plan(
    db: AsyncSession,
    *,
    company: Company,
    found: SaftEntries,
    til: date | None = None,
    year: int | None = None,
    require_opening: bool = True,
    account_mappings: Mapping[str, AccountMappingChoice] | None = None,
) -> VoucherImport:
    """What posting ``found``'s vouchers through ``til`` would do. Stores nothing.

    ``year`` is the year the file is for. Left out, it is the company's first
    year in Myntos, which is the only year one file on its own can bring: a
    later year needs the years before it in Myntos already, and an earlier one
    needs a year opened, which is :mod:`myntos.saft.move`'s to do.

    ``require_opening`` False is for :mod:`myntos.saft.move`, which posts the
    opening balance itself in the same transaction, or knows there is none to
    post: a company whose books start in the file's own year opens at zero.
    """
    balances = found.balances
    check_company(company, balances.orgnr, balances.company_name)
    first_row = await opening.first_year(db, company)
    first = first_row.year if first_row is not None else balances.start.year
    wanted = first if year is None else year
    if balances.start != date(wanted, 1, 1) or wanted < first:
        raise SaftWrongYearError(
            f"filen gjelder {balances.start.isoformat()} til {balances.end.isoformat()}. Bilagene "
            f"hentes for {wanted}, det første året i Myntos: last opp SAF-T-filen for {wanted}, "
            "fra 1. januar"
            if year is None
            else f"filen gjelder {balances.start.isoformat()} til {balances.end.isoformat()}, "
            f"ikke {wanted} fra 1. januar"
        )
    year_row = (
        first_row
        if wanted == first
        else await db.scalar(
            select(FinancialYear).where(
                FinancialYear.company_id == company.id, FinancialYear.year == wanted
            )
        )
    )
    first = wanted
    start = date(first, 1, 1)
    through = min(til or balances.end, balances.end, date(first, 12, 31))
    if company.wound_up_on is not None and company.wound_up_on.year == first:
        through = min(through, company.wound_up_on)
    source = ImportSource(
        software=balances.software,
        audit_file_version=balances.audit_file_version,
        orgnr=balances.orgnr,
        company_name=balances.company_name,
        start=balances.start,
        end=balances.end,
    )
    findings: list[Finding] = []

    # --- What has to be in place -----------------------------------------------
    standing = await opening.state(db, company=company)
    if standing.standing is None and require_opening:
        findings.append(
            feil(
                "inngaende_balanse_mangler",
                f"Inngående balanse for {first} er ikke ført. Før den fra den samme SAF-T-filen "
                "på siden Inngående balanse først: bilagene bygger videre på den.",
            )
        )
    if year_row is not None and year_row.closed_at is not None:
        findings.append(
            feil(
                "aaret_er_avsluttet",
                f"Regnskapsåret {first} er avsluttet i Myntos, og bilag kan bare føres i et åpent "
                "år.",
            )
        )
    if through < start:
        findings.append(
            feil("ingen_periode", f"«Til og med» må være 1. januar {first} eller senere.")
        )
    count, earliest = (
        await db.execute(
            select(func.count(), func.min(Transaction.gl_posting_date))
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, IMPORT_JOURNAL_ID)),
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date >= start,
                Transaction.gl_posting_date <= through,
            )
        )
    ).one()
    if count:
        findings.append(
            feil(
                "bilag_i_perioden",
                f"Myntos har allerede {count} bilag fra {_day(earliest)} til {_day(through)} som "
                "ikke kom fra filen. Bilagene i filen ville kommet i tillegg, og de samme kjøpene "
                f"og salgene ville stått to ganger. Hent bilagene til og med dagen før "
                f"{_day(earliest)}, eller reverser bilagene i Myntos først.",
            )
        )

    journal = await _journal(db, company, create=False)
    existing_meta: dict[str, tuple[date, str, Decimal]] = {}
    if journal is not None:
        meta_rows = (
            await db.execute(
                select(
                    Transaction.transaction_id,
                    Transaction.gl_posting_date,
                    Transaction.description,
                    func.coalesce(func.sum(TransactionLine.debit), 0),
                )
                .outerjoin(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
                .where(Transaction.journal_id == journal.id)
                .group_by(
                    Transaction.id,
                    Transaction.transaction_id,
                    Transaction.gl_posting_date,
                    Transaction.description,
                )
            )
        ).all()
        for tx_id, gl_date, tx_desc, total_dr in meta_rows:
            existing_meta[str(tx_id)] = (gl_date, str(tx_desc or ""), Decimal(str(total_dr)))
    existing: set[str] = set(existing_meta)
    accounts, groupings = await chart_of(db, company, first)
    is_farm = landbruk.is_enabled(company)
    ib_moved = account_map(standing.standing, balances.accounts)
    if account_mappings is None:
        saved_mappings = await load_company_mappings(db, company)
        effective_choices: Mapping[str, AccountMappingChoice] = saved_mappings
        moved = {**ib_moved, **{k: v.target_number for k, v in saved_mappings.items()}}
    else:
        effective_choices = account_mappings
        # Preserve standing opening-balance account moves unless explicitly overridden.
        moved = {**ib_moved, **{k: v.target_number for k, v in account_mappings.items()}}
    source_accounts = {account.account_id: account for account in balances.accounts}
    sorting = _Dimensions(
        company, balances.analysis, source_accounts, await _company_dimensions(db, company)
    )
    parties = list(await db.scalars(select(Party).where(Party.company_id == company.id)))
    register = {(record.kind, record.party_id): record for record in balances.register}
    tax_codes = {
        code.code: code
        for code in await db.scalars(select(TaxCode).where(TaxCode.company_id == company.id))
    }
    file_codes = balances.tax_codes or {}
    vat_accounts = {OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, VAT_SETTLEMENT_ACCOUNT} | {
        number
        for account in balances.accounts
        if folds_into_vat_settlement(number := target_account(account.account_id), account)
        and number is not None
    }

    # --- The vouchers --------------------------------------------------------------
    vouchers: list[PlannedVoucher] = []
    already = later = before = split = dropped_codes = codes_shared = 0
    reverse_charges: set[str] = set()
    reverse_charge_lines = turned = based = 0
    unbalanced: list[str] = []
    zero_amount_vat: list[str] = []
    invalid_tax_rates: list[str] = []
    unknown_accounts: set[str] = set()
    unknown_codes: set[str] = set()
    vat_folded: set[str] = set()
    several_codes: list[str] = []
    source_line_counts: dict[str, int] = defaultdict(int)
    sources_by_target: dict[str, set[str]] = defaultdict(set)
    missing: dict[str, dict[str, SourceAccount]] = defaultdict(dict)
    parties_to_add: list[PartyToAdd] = []
    party_pks: dict[tuple[PartyKind, str], int | None] = {}
    taken = {(party.party_type, party.party_id) for party in parties}

    def party_for(kind: PartyKind, party_id: str) -> int | None:
        key = (kind, party_id)
        if key not in party_pks:
            record = register.get(key) or PartyRecord(
                kind=kind,
                party_id=party_id,
                name=party_id,
                orgnr=None,
                address_line=None,
                postal_code=None,
                city=None,
            )
            party_type = PartyType(kind)
            matched = match_party(parties, party_type, record.orgnr, record.name)
            if matched is None:
                parties_to_add.append(party_to_add(record, party_type, taken))
            party_pks[key] = matched.id if matched is not None else None
        return party_pks[key]

    # Visma eAccounting, PowerOffice, 24SevenOffice, Xledger and Unimicro can
    # reuse TransactionID "1" across separate <Journal> blocks (e.g. K-1 and L-1).
    # Disambiguate colliding IDs with the journal tag while keeping single-series
    # files (Tripletex, Fiken) on "2026-240". Because a newer SAF-T export can
    # introduce a second journal sharing a TransactionID that was earlier
    # imported under the legacy unsuffixed key ("2026-1"), match colliding
    # candidates against existing unsuffixed vouchers by date + amount (+ desc)
    # so previously imported vouchers are never posted a second time.
    tx_key_counts: dict[tuple[int, str], int] = defaultdict(int)
    for tx in found.transactions:
        tx_key_counts[(tx.period_year or tx.on.year, tx.transaction_id)] += 1
    colliding_keys = {key for key, cnt in tx_key_counts.items() if cnt > 1}

    # Pre-match colliding vouchers against any legacy unsuffixed voucher number
    # already in IMPORT so each existing legacy voucher is claimed at most once.
    legacy_candidates: dict[str, list[tuple[int, date, date, str, Decimal]]] = defaultdict(list)
    for tx_idx, tx in enumerate(found.transactions):
        tx_key = (tx.period_year or tx.on.year, tx.transaction_id)
        if tx_key not in colliding_keys:
            continue
        tx_desc = (tx.description or f"Bilag {tx.transaction_id}")[:255]
        for on, src_lines in sorted(parts_by_date(tx).items()):
            if on < start or on > through:
                continue
            legacy_no = voucher_number(tx, on, include_journal=False)
            if legacy_no in existing_meta:
                total_dr = sum((max(ZERO, ln.amount) for ln in src_lines), ZERO)
                legacy_candidates[legacy_no].append((tx_idx, on, on, tx_desc, total_dr))

    matched_legacy_parts: set[tuple[int, date]] = set()
    for legacy_no, cands in legacy_candidates.items():
        ex_date, ex_desc, ex_total = existing_meta[legacy_no]
        chosen = next(
            (c for c in cands if c[1] == ex_date and c[3] == ex_desc and c[4] == ex_total),
            None,
        )
        if chosen is None:
            chosen = next((c for c in cands if c[1] == ex_date and c[4] == ex_total), None)
        if chosen is None and len(cands) == 1:
            chosen = cands[0]
        if chosen is not None:
            matched_legacy_parts.add((chosen[0], chosen[1]))

    seen_in_file: dict[str, int] = defaultdict(int)
    allocated_numbers: set[str] = set()

    for tx_idx, transaction in enumerate(found.transactions):
        parts = parts_by_date(transaction)
        if len(parts) > 1:
            split += 1
        tx_key = (transaction.period_year or transaction.on.year, transaction.transaction_id)
        for on, source_lines in sorted(parts.items()):
            if on < start:
                before += 1
                continue
            if on > through:
                later += 1
                continue
            is_colliding = tx_key in colliding_keys
            journal_no = voucher_number(transaction, on, include_journal=True)
            base_number = journal_no if is_colliding else voucher_number(transaction, on)
            number = base_number
            if number in allocated_numbers:
                counter = max(seen_in_file[base_number] + 1, 2)
                while True:
                    suffix = f"-{counter}"
                    candidate = f"{base_number[: 64 - len(suffix)]}{suffix}"
                    if candidate not in allocated_numbers:
                        number = candidate
                        seen_in_file[base_number] = counter
                        break
                    counter += 1
            else:
                seen_in_file[base_number] = max(seen_in_file[base_number], 1)
            allocated_numbers.add(number)
            if (
                number in existing
                or (not is_colliding and journal_no in existing)
                or (tx_idx, on) in matched_legacy_parts
            ):
                already += 1
                continue
            if sum((line.amount for line in source_lines), ZERO) != ZERO:
                unbalanced.append(number)
                continue
            lines: list[PlannedLine] = []
            records: set[str] = set()
            has_zero_amount_vat = False
            has_invalid_tax_rate = False
            for index, source_line in enumerate(source_lines, start=1):
                if source_line.amount == ZERO:
                    if all(tax.debit_tax == tax.credit_tax == ZERO for tax in source_line.taxes):
                        continue
                    # A zero-amount line carrying non-zero VAT cannot be posted
                    # (TransactionLine requires debit > 0 XOR credit > 0); refuse
                    # in plan() rather than crashing with 500 in post().
                    has_zero_amount_vat = True
                    continue
                line = vat_as_kept(source_line, file_codes)
                if len(line.taxes) < len(source_line.taxes):
                    reverse_charge_lines += 1
                    reverse_charges.add(line.taxes[0].code)
                elif line is not source_line:
                    pairs = list(zip(source_line.taxes, line.taxes, strict=True))
                    turned += any(
                        (written.debit_tax, written.credit_tax) != (kept.debit_tax, kept.credit_tax)
                        for written, kept in pairs
                    )
                    based += any(written.base != kept.base for written, kept in pairs)
                source_line_counts[line.account_id] += 1
                source_acct = source_accounts.get(line.account_id)
                locked = locked_reason_for(line.account_id, source_acct, is_farm=is_farm)
                default_target = target_account(line.account_id)
                account_number = (
                    moved.get(line.account_id) if locked is None else None
                ) or default_target
                if account_number is None:
                    unknown_accounts.add(line.account_id)
                    continue
                if vat_home(account_number) != account_number:
                    vat_folded.add(line.account_id)
                    account_number = vat_home(account_number)
                if locked is None:
                    sources_by_target[account_number].add(line.account_id)
                if account_number not in accounts:
                    named = source_acct or SourceAccount(
                        account_id=line.account_id,
                        description="",
                        grouping_category=None,
                        grouping_code=None,
                        opening=ZERO,
                        closing=ZERO,
                    )
                    missing[account_number][line.account_id] = named
                party_pk = (
                    party_for(line.party_kind, line.party_id)
                    if line.party_kind is not None and line.party_id
                    else None
                )
                text = line.description or transaction.description
                if line.account_id != account_number:
                    text = f"{text} ({line.account_id})"
                shares = vat_parts(line)
                if shares is None:
                    several_codes.append(number)
                    # Read on with the first code alone, so the rest of the
                    # review is still there to read; the finding stops the post.
                    shares = [(line.amount, line.taxes[0])]
                elif len(shares) > 1:
                    codes_shared += 1
                raw_curr = (line.currency_code or "").strip().upper()
                safe_currency_code: str | None = (
                    raw_curr
                    if len(raw_curr) == 3
                    and raw_curr.isascii()
                    and raw_curr.isalpha()
                    and raw_curr != "NOK"
                    else None
                )
                safe_curr_amt_total: Decimal | None = None
                if (
                    safe_currency_code is not None
                    and line.currency_amount is not None
                    and line.currency_amount.is_finite()
                    and abs(line.currency_amount.adjusted()) <= 18
                ):
                    try:
                        safe_curr_amt_total = line.currency_amount.quantize(ZERO)
                    except InvalidOperation:
                        safe_curr_amt_total = None
                currency_amounts = (
                    _shared(safe_curr_amt_total, [amount for amount, _ in shares])
                    if safe_curr_amt_total is not None and len(shares) > 1
                    else [safe_curr_amt_total] * len(shares)
                )
                sorted_by = sorting.of(line)
                for part, ((amount, taxed), currency_amount) in enumerate(
                    zip(shares, currency_amounts, strict=True)
                ):
                    tax_code: str | None = None
                    spesifikasjon: str | None = None
                    if taxed is not None:
                        standard, spesifikasjon, mapped_to_na = resolve_tax_code(
                            taxed.code, file_codes
                        )
                        code = tax_codes.get(standard)
                        no_vat = taxed.debit_tax == taxed.credit_tax == ZERO
                        is_compensation = taxed.code.strip().upper().endswith("-K")
                        is_silent = no_vat and (
                            standard in _SILENT_CODES
                            or (
                                taxed.percentage == ZERO
                                and (mapped_to_na or is_placeholder_tax_code(standard))
                            )
                        )
                        if is_compensation or (code is None and not is_silent):
                            unknown_codes.add(taxed.code)
                        elif code is None:
                            dropped_codes += 1
                        else:
                            tax_code = code.code
                    tax_rate: Decimal | None = None
                    if tax_code is not None and taxed is not None:
                        if (
                            not taxed.percentage.is_finite()
                            or taxed.percentage < ZERO
                            or taxed.percentage >= Decimal("100000")
                        ):
                            has_invalid_tax_rate = True
                            continue
                        computed_rate = (taxed.percentage / 100).quantize(_RATE)
                        if computed_rate < ZERO or computed_rate >= Decimal("1000"):
                            has_invalid_tax_rate = True
                            continue
                        tax_rate = ZERO.quantize(_RATE) if computed_rate == ZERO else computed_rate
                    safe_exchange_rate: Decimal | None = None
                    if (
                        safe_currency_code is not None
                        and line.exchange_rate is not None
                        and line.exchange_rate.is_finite()
                        and ZERO < line.exchange_rate < Decimal("10000000000")
                    ):
                        safe_exchange_rate = line.exchange_rate.quantize(Decimal("0.00000001"))
                    lines.append(
                        PlannedLine(
                            record_id=_record_id(line, index, part, records),
                            account_number=account_number,
                            description=(text.strip() or "Bilag fra SAF-T-filen")[:255],
                            debit=max(ZERO, amount),
                            credit=-amount if amount < ZERO else ZERO,
                            party_pk=party_pk,
                            tax_code=tax_code,
                            tax_rate=tax_rate,
                            tax_base=abs(taxed.base) if tax_code and taxed else None,
                            debit_tax=taxed.debit_tax if tax_code and taxed else None,
                            credit_tax=taxed.credit_tax if tax_code and taxed else None,
                            spesifikasjon=spesifikasjon if tax_code else None,
                            currency_code=safe_currency_code,
                            currency_amount=currency_amount,
                            exchange_rate=safe_exchange_rate,
                            dimensions=sorted_by,
                        )
                    )
            if has_zero_amount_vat:
                zero_amount_vat.append(number)
                continue
            if has_invalid_tax_rate:
                invalid_tax_rates.append(number)
                continue
            if len(lines) < 2:
                # Nothing but lines of nothing: there is no entry to make.
                continue
            vouchers.append(
                PlannedVoucher(
                    voucher_no=number,
                    source_id=transaction.transaction_id,
                    on=on,
                    description=(transaction.description or f"Bilag {transaction.transaction_id}")[
                        :255
                    ],
                    document=_document(balances.software, transaction),
                    lines=tuple(lines),
                    voucher_type=(
                        SETTLEMENT_VOUCHER_TYPE
                        if _settles_vat(lines, vat_accounts)
                        else IMPORT_VOUCHER_TYPE
                    ),
                )
            )
    vouchers.sort(key=lambda v: (v.on, v.voucher_no))

    # --- What it found -------------------------------------------------------------
    if unbalanced:
        findings.append(
            feil(
                "bilag_i_ubalanse",
                f"{len(unbalanced)} bilag i filen går ikke i null og kan ikke føres: "
                + ", ".join(unbalanced[:_NAMED])
                + (" …" if len(unbalanced) > _NAMED else "")
                + ". Ta ut filen på nytt; rett dem i det gamle programmet hvis det gjentar seg.",
            )
        )
    if zero_amount_vat:
        findings.append(
            feil(
                "nullbelop_med_mva",
                f"{len(zero_amount_vat)} bilag i filen har en linje med 0,00 kr i beløp og "
                "mva-beløp samtidig, som ikke kan føres: "
                + ", ".join(zero_amount_vat[:_NAMED])
                + (" …" if len(zero_amount_vat) > _NAMED else "")
                + ". Rett bilaget i det gamle programmet eller ta ut filen på nytt.",
            )
        )
    if invalid_tax_rates:
        unique_invalid_rates = list(dict.fromkeys(invalid_tax_rates))
        findings.append(
            feil(
                "ugyldig_mva_sats",
                f"{len(unique_invalid_rates)} bilag i filen har en ugyldig mva-sats som ikke kan "
                "føres: "
                + ", ".join(unique_invalid_rates[:_NAMED])
                + (" …" if len(unique_invalid_rates) > _NAMED else "")
                + ". Rett bilaget i det gamle programmet eller ta ut filen på nytt.",
            )
        )
    if unknown_accounts:
        findings.append(
            feil(
                "ukjent_konto",
                "Disse kontoene i filen begynner ikke med et firesifret kontonummer i klasse 1 "
                "til 8, og Myntos vet ikke hvor de skal: "
                + ", ".join(sorted(unknown_accounts)[:_NAMED])
                + ".",
            )
        )
    if unknown_codes:
        findings.append(
            feil(
                "mva_kode_ukjent",
                "Bilagene bruker mva-koder Myntos ikke fører: "
                + ", ".join(sorted(unknown_codes))
                + ". Koder for kompensasjon (-K) gjelder kommuner og ideelle organisasjoner.",
            )
        )
    if several_codes:
        findings.append(
            feil(
                "flere_mva_koder",
                f"{len(several_codes)} av linjene har flere mva-koder med grunnlag som til sammen "
                "er mer enn linjens beløp, så Myntos kan ikke se hvor mye av linjen hver kode "
                "gjelder. Bilag "
                + ", ".join(list(dict.fromkeys(several_codes))[:_NAMED])
                + (" …" if len(set(several_codes)) > _NAMED else "")
                + ". Si fra under «Meld feil eller ønsker», så ser vi på hvordan det gamle "
                "programmet har ført dem.",
            )
        )
    by_number = {number: list(sources.values()) for number, sources in missing.items()}
    accounts_to_add, notes = propose_accounts(
        first,
        by_number,
        accounts,
        groupings,
        compare_existing=False,
        account_mappings=effective_choices,
    )
    findings.extend(notes)
    if accounts_to_add:
        findings.append(
            feil(
                "kontoer_mangler",
                f"Bilagene fører på {len(accounts_to_add)} kontoer som ikke finnes i kontoplanen "
                "ennå. Legg dem til med navnet og grupperingen fra filen.",
            )
        )
    merged_non_farm = sorted(
        number
        for number, src_ids in sources_by_target.items()
        if len(src_ids) > 1
        and not all(_FARM_ACCOUNT.match(src_id) is not None for src_id in src_ids)
    )
    if merged_non_farm:
        findings.append(
            merknad(
                "kontoer_slatt_sammen",
                "Filen har flere underkontoer under samme firesifrede konto ("
                + ", ".join(
                    f"{number}: " + ", ".join(sorted(sources_by_target[number]))
                    for number in merged_non_farm[:4]
                )
                + (" …" if len(merged_non_farm) > 4 else "")
                + "). De føres på samme konto med koden fra filen i teksten; du kan skille dem "
                "ut til egne kontoer i gjennomgangen før føring.",
            )
        )
    findings.extend(sorting.findings())
    if parties_to_add:
        findings.append(
            feil(
                "parter_mangler",
                f"Bilagene nevner {len(parties_to_add)} kunder og leverandører som ikke finnes i "
                "Myntos ennå. Legg dem til, så får linjene dem.",
            )
        )
    ib_only_moved = {
        src: tgt
        for src, tgt in ib_moved.items()
        if src not in effective_choices and target_account(src) != tgt
    }
    if ib_only_moved:
        findings.append(
            merknad(
                "konto_som_inngaende_balanse",
                "Inngående balanse fører "
                + ", ".join(
                    f"{source} på {target}" for source, target in sorted(ib_only_moved.items())
                )
                + ", og bilagene følger den.",
            )
        )
    if vat_folded:
        findings.append(
            merknad(
                "mva_underkonto",
                "Filen fører mva på " + ", ".join(sorted(vat_folded)) + ". Myntos har en "
                "konto for utgående mva (2700) og en for inngående (2710), og linjene står der, "
                "med kontoen fra filen i teksten.",
            )
        )
    if reverse_charge_lines:
        findings.append(
            merknad(
                "omvendt_avgift_samlet",
                f"{reverse_charge_lines} av linjene i filen fører omvendt avgiftsplikt (kode "
                + ", ".join(sorted(reverse_charges))
                + ") som to mva-oppføringer på samme linje, en for mva-en som skal betales og "
                "en for fradraget, slik Fiken gjør. Myntos fører dem som en oppføring, med "
                "linjens beløp som grunnlag når filen har 0, og mva-meldingen får både den "
                "utgående mva-en og fradraget.",
            )
        )
    if turned:
        findings.append(
            merknad(
                "mva_paa_linjens_side",
                f"{turned} av linjene i filen har mva-beløpet på motsatt side av linjen. Fiken "
                "fører all mva som debet, også på salg; Myntos fører mva-en samme vei som "
                "linjen, så et salg gir utgående mva og en kreditnota trekker den fra.",
            )
        )
    if based:
        findings.append(
            merknad(
                "mva_grunnlag_fra_linjen",
                f"{based} av linjene i filen har grunnlag 0, men mva som er satsen av linjens "
                "beløp. Myntos bruker linjens beløp som grunnlag, så mva-meldingen får "
                "grunnlaget med.",
            )
        )
    if codes_shared:
        findings.append(
            merknad(
                "mva_koder_delt",
                f"{codes_shared} av linjene i filen har flere mva-koder, som et salg med både 25 "
                "og 15 % mva på samme inntektskonto. Myntos fører en kode per linje, så hver av "
                "dem blir en linje per kode på samme konto, med grunnlaget og mva-beløpet fra "
                "filen.",
            )
        )
    if split:
        findings.append(
            merknad(
                "bilag_delt_paa_dato",
                f"{split} bilag i filen har linjer på flere datoer, som en faktura og betalingen "
                "av den. Myntos fører hver dato for seg, med datoen bak bilagsnummeret.",
            )
        )
    if already:
        findings.append(
            merknad(
                "allerede_hentet",
                f"{already} bilag er hentet før og hoppes over.",
            )
        )
    if later:
        findings.append(
            merknad(
                "bilag_etter_perioden",
                f"{later} bilag er datert etter {_day(through)} og blir ikke med nå.",
            )
        )
    if before:
        findings.append(
            merknad(
                "bilag_for_aaret",
                f"{before} bilag er datert før {_day(start)}. De hører til året før, og er med "
                "i inngående balanse eller i filen for det året.",
            )
        )
    if dropped_codes:
        findings.append(
            merknad(
                "mva_kode_utelatt",
                f"{dropped_codes} linjer har en mva-kode uten mva som ikke kommer med i "
                "mva-meldingen (0, 7 eller 20-22). Linjene føres uten kode.",
            )
        )
    if any(line.tax_code for voucher in vouchers for line in voucher.lines):
        findings.append(
            merknad(
                "mva_meldinger_sendt",
                "Bilagene har mva, og Mva-siden i Myntos regner dem med i terminene sine. Har det "
                "gamle programmet sendt mva-meldingen for en termin, skal den ikke sendes på nytt "
                "fra Myntos: Myntos vet ikke at den er sendt.",
            )
        )
    if not vouchers and not unbalanced and not zero_amount_vat and not invalid_tax_rates:
        findings.append(
            merknad("ingen_bilag", f"Filen har ingen nye bilag til og med {_day(through)}.")
        )

    months: dict[int, list[PlannedVoucher]] = defaultdict(list)
    for voucher in vouchers:
        months[voucher.on.month].append(voucher)
    return VoucherImport(
        source=source,
        year=first,
        through=through,
        vouchers=vouchers,
        already_imported=already,
        later=later,
        months=[
            MonthCount(
                month=month,
                vouchers=len(items),
                total=sum((v.total for v in items), ZERO),
            )
            for month, items in sorted(months.items())
        ],
        accounts_to_add=accounts_to_add,
        parties_to_add=parties_to_add,
        findings=findings,
        dimensions_to_add=sorting.to_add(),
        source_line_counts=dict(source_line_counts),
    )
