"""MVA account balance checks and settlement posting onto 2740 Oppgjørskonto mva."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import CompoundSelect, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import kontoplan, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    ROUNDING_ACCOUNT,
    SETTLEMENT_JOURNAL_DESCRIPTION,
    SETTLEMENT_JOURNAL_ID,
    SETTLEMENT_JOURNAL_TYPE,
    SETTLEMENT_VOUCHER_TYPE,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import FilingNotSubmittableError
from myntos.domain.mva.models import FilingStatus, MvaFiling, MvaFilingElsewhere
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.mva.periods import terminer as build_terminer

SETTLEMENT_ACCOUNT = "2740"
ZERO = Decimal("0.00")
_LATE_SETTLEMENT_WINDOW = timedelta(days=115)
_SETTLEMENT_SOURCE_PREFIX = "MVA-"


@dataclass(frozen=True)
class VatBalances:
    """Output VAT owed (2700, credit side), input VAT claimed (2710, debit),
    and deductible import VAT claimed (2711, debit).
    """

    output: Decimal
    input: Decimal
    import_input: Decimal = ZERO

    @property
    def net(self) -> Decimal:
        return self.output - self.input - self.import_input


def _all_linked_settlement_vouchers(company: Company) -> CompoundSelect[tuple[int | None]]:
    """Every settlement voucher explicitly linked to any MVA filing of ``company``."""
    own = select(MvaFiling.settlement_transaction_pk).where(
        MvaFiling.company_id == company.id,
        MvaFiling.settlement_transaction_pk.is_not(None),
    )
    theirs = (
        select(MvaFilingElsewhere.voucher_pk)
        .join(MvaFiling, MvaFiling.id == MvaFilingElsewhere.filing_id)
        .where(
            MvaFiling.company_id == company.id,
            MvaFiling.status == FilingStatus.ANNET_PROGRAM.value,
            MvaFilingElsewhere.voucher_pk.is_not(None),
        )
    )
    return own.union(theirs)


async def vat_balances(
    db: AsyncSession, company: Company, termin: Termin, *, include_settlement: bool
) -> VatBalances:
    query = (
        select(
            Account.account_number,
            func.sum(TransactionLine.debit),
            func.sum(TransactionLine.credit),
        )
        .join(TransactionLine, TransactionLine.account_id == Account.id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.gl_posting_date >= termin.start,
            Transaction.gl_posting_date <= termin.end,
            Account.account_number.in_(
                (OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT)
            ),
        )
        .group_by(Account.account_number)
    )
    if not include_settlement:
        query = query.where(
            *ledger_service.not_a_settlement(),
            Transaction.id.not_in(_all_linked_settlement_vouchers(company)),
        )
    output = ZERO
    input_ = ZERO
    import_input = ZERO
    for number, raw_debit, raw_credit in await db.execute(query):
        debit = raw_debit or ZERO
        credit = raw_credit or ZERO
        if number == OUTPUT_VAT_ACCOUNT:
            output = credit - debit
        elif number == IMPORT_INPUT_VAT_ACCOUNT:
            import_input = debit - credit
        else:
            input_ = debit - credit
    return VatBalances(output=output, input=input_, import_input=import_input)


async def _settlement_journal(db: AsyncSession, company: Company) -> Journal:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == SETTLEMENT_JOURNAL_ID
        )
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=SETTLEMENT_JOURNAL_ID,
            description=SETTLEMENT_JOURNAL_DESCRIPTION,
            journal_type=SETTLEMENT_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()
    return journal


def _side(
    record_id: str, account: Account, amount: Decimal, *, debit: bool, text: str
) -> TransactionLine:
    """A line for ``amount``, flipped to the other side when it is negative."""
    if amount < ZERO:
        amount = -amount
        debit = not debit
    return TransactionLine(
        record_id=record_id,
        account=account,
        description=text,
        debit=amount if debit else ZERO,
        credit=ZERO if debit else amount,
    )


def _settlement_vouchers(
    company: Company, termin: Termin, category: Meldingskategori
) -> CompoundSelect[tuple[int | None]]:
    """The vouchers that earlier filings of this term of this melding settled it with.

    A term recorded as filed from another program counts the old program's own
    settlement, when the statement was made from the voucher the import brought
    over: that voucher moved the term's VAT onto 2740 as surely as one of
    Myntos's.
    """
    term = (
        MvaFiling.company_id == company.id,
        MvaFiling.year == termin.year,
        MvaFiling.period_type == termin.period_type.value,
        MvaFiling.period_index == termin.index,
        MvaFiling.category == category.value,
    )
    own = select(MvaFiling.settlement_transaction_pk).where(
        *term, MvaFiling.settlement_transaction_pk.is_not(None)
    )
    theirs = (
        select(MvaFilingElsewhere.voucher_pk)
        .join(MvaFiling, MvaFiling.id == MvaFilingElsewhere.filing_id)
        .where(
            *term,
            MvaFiling.status == FilingStatus.ANNET_PROGRAM.value,
            MvaFilingElsewhere.voucher_pk.is_not(None),
        )
    )
    return own.union(theirs)


async def _settled_already(
    db: AsyncSession, company: Company, termin: Termin, category: Meldingskategori
) -> VatBalances:
    """What earlier filings of this term of this melding already moved onto 2740.

    Read from the settlement vouchers those filings point at, plus any posted
    reversals of those settlement vouchers, rather than from the VAT accounts:
    with two meldinger the accounts hold both meldingers' VAT for the same dates
    and cannot say whose a krone is. Including reversals guarantees that
    reversing a settlement voucher (for example when undoing «Sendt fra et annet
    program») restores the term's unsettled VAT balance cleanly.
    """
    base = _settlement_vouchers(company, termin, category)
    rows = await db.execute(
        select(
            Account.account_number,
            func.sum(TransactionLine.debit),
            func.sum(TransactionLine.credit),
        )
        .join(TransactionLine, TransactionLine.account_id == Account.id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Account.company_id == company.id,
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            or_(
                Transaction.id.in_(base),
                Transaction.reverses_transaction_pk.in_(base),
            ),
            Account.account_number.in_(
                (OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT)
            ),
        )
        .group_by(Account.account_number)
    )
    output = ZERO
    input_ = ZERO
    import_input = ZERO
    for number, debit, credit in rows:
        # A settlement debits 2700 by the output VAT it moves and credits
        # 2710 / 2711 by the input VAT, so these are the amounts moved, signed as owed.
        if number == OUTPUT_VAT_ACCOUNT:
            output = (debit or ZERO) - (credit or ZERO)
        elif number == IMPORT_INPUT_VAT_ACCOUNT:
            import_input = (credit or ZERO) - (debit or ZERO)
        else:
            input_ = (credit or ZERO) - (debit or ZERO)
    return VatBalances(output=output, input=input_, import_input=import_input)


async def _rounding_to_settle(
    db: AsyncSession,
    company: Company,
    termin: Termin,
    naering: naering_module.Naering,
    setup: naering_module.Naeringer,
) -> Decimal:
    """What a settlement of this term puts on 7740 now, credited when positive.

    The melding's rounding to whole kroner, less what this term's earlier
    settlements already put there. Then 2740 holds, after every filing of the
    term, exactly what the newest one reported, which is what Skatteetaten
    assesses and what the payment clears. That includes an earlier settlement
    by the previous program: its own rounding on 7740 is counted like Myntos's.
    """
    from myntos.domain.mva import service as mva_service

    melding = await mva_service.build_melding(db, company, termin, naering, setup)
    base = _settlement_vouchers(company, termin, naering.category)
    debit, credit = (
        await db.execute(
            select(func.sum(TransactionLine.debit), func.sum(TransactionLine.credit))
            .join(Account, Account.id == TransactionLine.account_id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Account.company_id == company.id,
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                or_(
                    Transaction.id.in_(base),
                    Transaction.reverses_transaction_pk.in_(base),
                ),
                Account.account_number == ROUNDING_ACCOUNT,
            )
        )
    ).one()
    return melding.rounding - ((credit or ZERO) - (debit or ZERO))


def _settlement_source_id(termin: Termin, category: Meldingskategori) -> str:
    """Canonical ``source_document_id`` tagging a settlement voucher to its exact term."""
    return (
        f"{_SETTLEMENT_SOURCE_PREFIX}{termin.year}-{termin.period_type.value}-"
        f"{termin.index}-{category.value}"
    )


def _parse_settlement_source_id(
    raw: str | None,
) -> tuple[Termin, Meldingskategori] | None:
    """Parse ``MVA-<year>-<period_type>-<index>-<category>`` back into ``(Termin, category)``."""
    if not raw or not raw.startswith(_SETTLEMENT_SOURCE_PREFIX):
        return None
    parts = raw[len(_SETTLEMENT_SOURCE_PREFIX) :].split("-", 3)
    if len(parts) != 4:
        return None
    year_str, period_str, idx_str, cat_str = parts
    try:
        termin = Termin(PeriodType(period_str), int(year_str), int(idx_str))
        category = Meldingskategori(cat_str)
    except (ValueError, KeyError):
        return None
    return termin, category


def _settlement_day_for(company: Company, termin: Termin) -> date:
    return termin.end if company.wound_up_on is None else min(termin.end, company.wound_up_on)


def _match_term_from_description(
    description: str | None,
    candidates: Sequence[Termin],
    posting_date: date,
    company: Company,
) -> Termin | None:
    """Identify a term explicitly named in a settlement voucher's description."""
    desc_l = (description or "").strip().lower()
    if not desc_l:
        return None

    exact_label = [t for t in candidates if t.label.lower() in desc_l]
    if len(exact_label) == 1:
        return exact_label[0]

    name_and_year = [t for t in candidates if t.name.lower() in desc_l and str(t.year) in desc_l]
    if len(name_and_year) == 1:
        return name_and_year[0]

    recent = [
        t
        for t in candidates
        if _settlement_day_for(company, t)
        <= posting_date
        <= _settlement_day_for(company, t) + _LATE_SETTLEMENT_WINDOW
    ]
    if not recent:
        return None

    by_name = [t for t in recent if t.name.lower() in desc_l]
    if len(by_name) == 1:
        return by_name[0]

    by_ordinal = [
        t
        for t in recent
        if t.period_type is not PeriodType.AAR
        and re.search(
            rf"(?<!\d){t.index}\.\s*termin(?!\d)|(?<!\d)termin\s+{t.index}(?!\d)",
            desc_l,
        )
    ]
    if len(by_ordinal) == 1:
        return by_ordinal[0]

    return None


async def _resolve_unlinked_settlement_owner(
    db: AsyncSession,
    *,
    company: Company,
    tx: Transaction,
    moved: VatBalances,
    period_type: PeriodType,
    booked_cache: dict[Termin, VatBalances],
) -> tuple[Termin, Meldingskategori | None] | None:
    """Assign an unlinked settlement voucher deterministically to at most one term."""
    parsed = _parse_settlement_source_id(tx.source_document_id)
    if parsed is not None:
        return parsed

    d = tx.gl_posting_date
    candidates: list[Termin] = []
    for y in (d.year - 1, d.year):
        if 2000 <= y <= 2100:
            candidates.extend(build_terminer(period_type, y))

    described = _match_term_from_description(tx.description, candidates, d, company)
    if described is not None:
        return described, None

    same_day = [t for t in candidates if _settlement_day_for(company, t) == d]
    if len(same_day) == 1:
        return same_day[0], None

    ended = [
        t
        for t in candidates
        if _settlement_day_for(company, t)
        < d
        <= _settlement_day_for(company, t) + _LATE_SETTLEMENT_WINDOW
    ]
    if not ended:
        return None

    exact_amount_matches: list[Termin] = []
    for cand in ended:
        if cand not in booked_cache:
            booked_cache[cand] = await vat_balances(db, company, cand, include_settlement=False)
        booked = booked_cache[cand]
        if (
            booked.output == moved.output
            and booked.input == moved.input
            and booked.import_input == moved.import_input
        ):
            exact_amount_matches.append(cand)
    if exact_amount_matches:
        return max(exact_amount_matches, key=lambda t: t.end), None

    return max(ended, key=lambda t: t.end), None


async def _unlinked_settlements_for_term(
    db: AsyncSession,
    company: Company,
    termin: Termin,
    category: Meldingskategori,
    *,
    tagged_only: bool = False,
) -> VatBalances:
    """Unlinked settlement vouchers belonging to ``termin`` (on-time or posted late).

    Assigns every unlinked settlement voucher deterministically to at most one
    term via (1) canonical ``source_document_id`` tag, (2) term label/ordinal in
    the description, (3) exact term closing date, or (4) nearest/exact-amount
    ended term within 115 days before a late posting date. This ensures a late
    settlement (e.g. Jan-Feb settled on 10 April) closes its own term (blocking
    double-posting) without ever polluting or reversing the next term (Mar-Apr).
    """
    expected_src = _settlement_source_id(termin, category)
    date_filter = (
        (Transaction.source_document_id == expected_src)
        if tagged_only
        else or_(
            Transaction.source_document_id == expected_src,
            (
                (Transaction.gl_posting_date >= termin.start)
                & (Transaction.gl_posting_date <= termin.end + _LATE_SETTLEMENT_WINDOW)
            ),
        )
    )
    roots = list(
        await db.scalars(
            select(Transaction)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.is_(None),
                or_(
                    Journal.journal_id == SETTLEMENT_JOURNAL_ID,
                    Transaction.voucher_type == SETTLEMENT_VOUCHER_TYPE,
                ),
                Transaction.id.not_in(_all_linked_settlement_vouchers(company)),
                date_filter,
            )
            .order_by(Transaction.gl_posting_date.asc(), Transaction.id.asc())
        )
    )
    if not roots:
        return VatBalances(output=ZERO, input=ZERO, import_input=ZERO)

    root_ids = [r.id for r in roots]
    line_rows = await db.execute(
        select(
            func.coalesce(Transaction.reverses_transaction_pk, Transaction.id),
            Account.account_number,
            func.sum(TransactionLine.debit),
            func.sum(TransactionLine.credit),
        )
        .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Account.company_id == company.id,
            Transaction.posted_at.is_not(None),
            or_(
                Transaction.id.in_(root_ids),
                Transaction.reverses_transaction_pk.in_(root_ids),
            ),
            Account.account_number.in_(
                (OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT)
            ),
        )
        .group_by(
            func.coalesce(Transaction.reverses_transaction_pk, Transaction.id),
            Account.account_number,
        )
    )
    by_root: dict[int, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for root_pk, number, debit, credit in line_rows:
        if number == OUTPUT_VAT_ACCOUNT:
            by_root[int(root_pk)][OUTPUT_VAT_ACCOUNT] += (debit or ZERO) - (credit or ZERO)
        elif number == IMPORT_INPUT_VAT_ACCOUNT:
            by_root[int(root_pk)][IMPORT_INPUT_VAT_ACCOUNT] += (credit or ZERO) - (debit or ZERO)
        else:
            by_root[int(root_pk)][INPUT_VAT_ACCOUNT] += (credit or ZERO) - (debit or ZERO)

    booked_cache: dict[Termin, VatBalances] = {}
    output = ZERO
    input_ = ZERO
    import_input = ZERO
    for root in roots:
        acc_map = by_root.get(root.id)
        if not acc_map:
            continue
        moved = VatBalances(
            output=acc_map[OUTPUT_VAT_ACCOUNT],
            input=acc_map[INPUT_VAT_ACCOUNT],
            import_input=acc_map[IMPORT_INPUT_VAT_ACCOUNT],
        )
        if moved.output == ZERO and moved.input == ZERO and moved.import_input == ZERO:
            continue
        owner = await _resolve_unlinked_settlement_owner(
            db,
            company=company,
            tx=root,
            moved=moved,
            period_type=termin.period_type,
            booked_cache=booked_cache,
        )
        if owner is None:
            continue
        owner_termin, owner_cat = owner
        if owner_termin == termin and (owner_cat is None or owner_cat == category):
            output += moved.output
            input_ += moved.input
            import_input += moved.import_input

    return VatBalances(output=output, input=input_, import_input=import_input)


async def to_settle(
    db: AsyncSession,
    company: Company,
    termin: Termin,
    naering: naering_module.Naering | None = None,
    setup: naering_module.Naeringer | None = None,
) -> VatBalances:
    """What a settlement of this term would move onto 2740 now.

    **One melding:** the term's non-settlement postings on 2700, 2710, and 2711
    less settlements belonging to this term (vouchers linked to this term's
    filings or unlinked settlements resolved to this term, including late-posted
    settlements). A prior term's late-posted settlement falling inside this
    term's calendar dates (such as a Jan-Feb settlement dated 10 April) is
    matched to Jan-Feb and excluded from Mar-Apr so Jan-Feb cannot be posted
    twice while Mar-Apr stays untouched.

    **Two meldinger:** the melding's own output and input VAT as booked, less
    what this melding's earlier settlements of the term moved. The accounts
    hold both meldingers' VAT and cannot be split, so the melding is the only
    thing that can say what is this melding's; an amount booked on 2700
    without a code stays there, where the reconciliation on the MVA page shows
    it. As booked, in øre, and not as reported: the kroner would leave the
    øre on 2700 and 2710 for good.
    """
    from myntos.domain.mva import service as mva_service

    if setup is None:
        setup = await naering_module.load(db, company)
    chosen = naering if naering is not None else setup.main
    if not setup.is_split:
        booked = await vat_balances(db, company, termin, include_settlement=False)
        linked_settled = await _settled_already(db, company, termin, chosen.category)
        unlinked_settled = await _unlinked_settlements_for_term(
            db, company, termin, chosen.category
        )
        return VatBalances(
            output=booked.output - linked_settled.output - unlinked_settled.output,
            input=booked.input - linked_settled.input - unlinked_settled.input,
            import_input=(
                booked.import_input - linked_settled.import_input - unlinked_settled.import_input
            ),
        )
    melding = await mva_service.build_melding(db, company, termin, chosen, setup)
    already = await _settled_already(db, company, termin, chosen.category)
    tagged_unlinked = await _unlinked_settlements_for_term(
        db, company, termin, chosen.category, tagged_only=True
    )
    already = VatBalances(
        output=already.output + tagged_unlinked.output,
        input=already.input + tagged_unlinked.input,
        import_input=already.import_input + tagged_unlinked.import_input,
    )
    # Split-næring companies that also post deductible import VAT onto 2711 must
    # clear 2711 separately from 2710 so 2711 does not drift while 2710 goes negative.
    import_rows = list(
        await db.execute(
            select(
                TransactionLine.transaction_pk,
                Transaction.gl_posting_date,
                TransactionLine.debit,
                TransactionLine.credit,
            )
            .join(Account, Account.id == TransactionLine.account_id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date >= termin.start,
                Transaction.gl_posting_date <= termin.end,
                Account.account_number == IMPORT_INPUT_VAT_ACCOUNT,
                *ledger_service.not_a_settlement(),
            )
        )
    )
    booked_import_input = ZERO
    if import_rows:
        tx_pks = sorted({int(row[0]) for row in import_rows})
        basis_rows = list(
            await db.execute(
                select(
                    TransactionLine.transaction_pk,
                    Transaction.gl_posting_date,
                    Account.account_number,
                )
                .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                .join(Account, Account.id == TransactionLine.account_id)
                .join(TaxCode, TaxCode.id == TransactionLine.tax_code_id)
                .where(
                    TransactionLine.transaction_pk.in_(tx_pks),
                    TaxCode.is_reportable.is_(True),
                )
            )
        )
        tx_category: dict[int, Meldingskategori] = {}
        for tx_pk, gl_date, acc_no in basis_rows:
            tx_category.setdefault(int(tx_pk), setup.of_line(gl_date, str(acc_no)))
        for tx_pk, _gl_date, debit, credit in import_rows:
            owner = tx_category.get(int(tx_pk), setup.main.category)
            if owner is chosen.category:
                booked_import_input += (debit or ZERO) - (credit or ZERO)

    booked_regular_input = melding.booked_input_vat - booked_import_input
    return VatBalances(
        output=melding.booked_output_vat - already.output,
        input=booked_regular_input - already.input,
        import_input=booked_import_input - already.import_input,
    )


async def post_settlement(
    db: AsyncSession,
    *,
    company: Company,
    termin: Termin,
    created_by_user_id: int | None,
    naering: naering_module.Naering | None = None,
    setup: naering_module.Naeringer | None = None,
) -> Transaction | None:
    """Move the period's 2700 and 2710 onto 2740, dated the last day of the period.

    ``None`` when there is nothing to move (nullmelding or zero-diff correction).
    With two meldinger each settles in its own voucher onto the same 2740 so
    ``mva_oppgjor``/``mva_tilgode`` clear total VAT owed. The melding is in whole
    kroner, so øre rounding goes on 7740 (:func:`_rounding_to_settle`).
    """
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    if setup is None:
        setup = await naering_module.load(db, company)
    chosen = naering if naering is not None else setup.main
    balances = await to_settle(db, company, termin, chosen, setup)
    rounding = await _rounding_to_settle(db, company, termin, chosen, setup)
    if (
        balances.output == ZERO
        and balances.input == ZERO
        and balances.import_input == ZERO
        and rounding == ZERO
    ):
        return None

    if rounding != ZERO:
        await kontoplan.ensure_seeded_account(db, company=company, number=ROUNDING_ACCOUNT)
    accounts = await ledger_service._accounts_by_number(db, company)
    # Dated on the term's last day, unless the company was wound up inside the
    # term: its books end on that day, and nothing may be dated after it
    # (company.wound_up_on).
    on = termin.end if company.wound_up_on is None else min(termin.end, company.wound_up_on)
    financial_year = await ledger_service.ensure_financial_year(db, company, on.year, on=on)
    journal = await _settlement_journal(db, company)
    text = (
        f"Mva-oppgjør {chosen.label.lower()} {termin.label}"
        if setup.is_split
        else f"Mva-oppgjør {termin.label}"
    )[:255]

    lines: list[TransactionLine] = []
    if balances.output != ZERO:
        lines.append(
            _side("1", accounts[OUTPUT_VAT_ACCOUNT], balances.output, debit=True, text=text)
        )
    if balances.input != ZERO:
        lines.append(
            _side("2", accounts[INPUT_VAT_ACCOUNT], balances.input, debit=False, text=text)
        )
    if balances.import_input != ZERO:
        lines.append(
            _side(
                "2b",
                accounts[IMPORT_INPUT_VAT_ACCOUNT],
                balances.import_input,
                debit=False,
                text=text,
            )
        )
    if balances.net - rounding != ZERO:
        lines.append(
            _side(
                "3", accounts[SETTLEMENT_ACCOUNT], balances.net - rounding, debit=False, text=text
            )
        )
    if rounding != ZERO:
        lines.append(_side("4", accounts[ROUNDING_ACCOUNT], rounding, debit=False, text=text))
    if len(lines) < 2:
        # Output and input equal and opposite on a single account is not a
        # shape the two-account sum can produce; refusing beats posting a
        # one-line voucher the engine would reject anyway.
        return None

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=on.month,
        transaction_date=on,
        gl_posting_date=on,
        description=text,
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        source_document_id=_settlement_source_id(termin, chosen.category),
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = lines
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    return transaction


async def post_settlement_for_filing(
    db: AsyncSession,
    *,
    company: Company,
    filing: MvaFiling,
    created_by_user_id: int | None,
) -> Transaction | None:
    """Post a missing 2740 settlement voucher for an already-filed ``MvaFiling``.

    Used to recover cleanly after a filed MVA return could not book its
    settlement immediately (for example because the financial year or period
    was locked at submission time). Idempotent when ``settlement_transaction_pk``
    is already populated.
    """
    from myntos.domain.mva import service as mva_service

    if not FilingStatus(filing.status).is_filed:
        raise FilingNotSubmittableError(
            "kan ikke bokføre mva-oppgjør for en melding som ikke er sendt inn"
        )
    if filing.settlement_transaction_pk is not None:
        return None
    termin = mva_service.termin_of_filing(filing)
    setup = await naering_module.load(db, company)
    base_chosen = setup.get(filing.category) if setup.is_split else setup.main
    chosen = replace(base_chosen, period_type=termin.period_type)
    settlement = await post_settlement(
        db,
        company=company,
        termin=termin,
        created_by_user_id=created_by_user_id,
        naering=chosen,
        setup=setup,
    )
    if settlement is not None:
        filing.settlement_transaction_pk = settlement.id
        filing.error = None
        await db.flush()
    elif filing.error and "2740" in filing.error:
        filing.error = None
        await db.flush()
    return settlement


@dataclass(frozen=True)
class SettlementVoucherInfo:
    """Voucher number and reversal state for one linked MVA settlement voucher."""

    voucher_id: int
    voucher_no: str
    is_reversed: bool
    reversal_voucher_id: int | None
    reversal_voucher_no: str | None


async def settlement_voucher_info(
    db: AsyncSession, company: Company, voucher_pks: Sequence[int]
) -> dict[int, SettlementVoucherInfo]:
    """Batch-resolve voucher numbers and reversal status for linked settlement vouchers."""
    unique_pks = sorted({int(pk) for pk in voucher_pks if pk is not None})
    if not unique_pks:
        return {}
    tx_rows = (
        await db.execute(
            select(Transaction.id, Transaction.transaction_id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.id.in_(unique_pks),
                Transaction.posted_at.is_not(None),
            )
        )
    ).all()
    if not tx_rows:
        return {}
    found_pks = [int(pk) for pk, _ in tx_rows]
    rev_rows = (
        await db.execute(
            select(
                Transaction.reverses_transaction_pk,
                Transaction.id,
                Transaction.transaction_id,
            )
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.in_(found_pks),
                Transaction.posted_at.is_not(None),
            )
            .order_by(Transaction.id.desc())
        )
    ).all()
    reversals: dict[int, tuple[int, str]] = {}
    for orig_pk, rev_id, rev_no in rev_rows:
        if orig_pk is not None:
            reversals.setdefault(int(orig_pk), (int(rev_id), str(rev_no)))
    return {
        int(pk): SettlementVoucherInfo(
            voucher_id=int(pk),
            voucher_no=str(vno),
            is_reversed=int(pk) in reversals,
            reversal_voucher_id=reversals[int(pk)][0] if int(pk) in reversals else None,
            reversal_voucher_no=reversals[int(pk)][1] if int(pk) in reversals else None,
        )
        for pk, vno in tx_rows
    }


async def unsettled_terms(db: AsyncSession, company: Company, year: int) -> list[str]:
    """The year's terms whose VAT has not been moved onto 2740, for the year-end check.

    Checks each term via :func:`to_settle` so a previous term's late-posted
    settlement dated inside the next term never falsely clears or flips another
    term's unsettled status, and split-næring companies evaluate each melding's
    own terms independently.
    """
    from myntos.domain.mva import service as mva_service

    if not vatstatus.was_registered_during(company, date(year, 1, 1), date(year, 12, 31)):
        return []
    setup = await naering_module.load(db, company)
    labels: list[str] = []
    if not setup.is_split:
        effective = await mva_service.effective_naering_for_year(
            db, company, setup.main, setup, year
        )
        for termin in effective.terminer(year):
            balances = await to_settle(db, company, termin, effective, setup)
            if balances.output != ZERO or balances.input != ZERO or balances.import_input != ZERO:
                labels.append(termin.label)
        return labels
    for chosen in setup.all:
        effective = await mva_service.effective_naering_for_year(db, company, chosen, setup, year)
        for termin in effective.terminer(year):
            remaining = await to_settle(db, company, termin, effective, setup)
            if (
                remaining.output != ZERO
                or remaining.input != ZERO
                or remaining.import_input != ZERO
            ):
                labels.append(f"{termin.label} ({effective.label.lower()})")
    return labels
