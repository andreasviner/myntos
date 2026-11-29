"""Deterministic bookkeeping checks for «KI-revisor» (docs/analyse.md, WP7).

Every check is a pure query over one company's posted ledger (and, where noted,
its stored KI tags when ``company.ki_enabled`` is true: rule 10) returning
:class:`CheckFinding` objects with a stable ``(code, subject)`` key, verified
voucher references and a minimum severity floor the model may never lower.

**Every legal premise below is checked against the area's doc before shipping:**

- ``bilag_uten_dokument``: bokføringsloven § 10, bokføringsforskriften §§ 5-1,
  5-12. A standing income/cost voucher in ``KONTANT`` or ``MANUELT`` with
  neither an attachment (``bilag_attachment``) nor a written explanation
  (``voucher_explanation``). Floor: ``se-pa`` (docs/analyse.md).
- ``mulig_dobbeltforing``: same party (or ``motpart`` tag), same side/sign,
  same gross voucher amount, within 7 days, neither reversed.
- ``kostnad_kan_vaere_driftsmiddel``: skatteloven § 14-40 (docs/anlegg.md,
  :mod:`myntos.domain.anlegg.rules`): cost basis (ex. deductible VAT, incl.
  non-deductible VAT) at or above the year's capitalisation limit (30 000 kr
  from 2024; 15 000 kr before 2024) on an equipment/asset-candidate cost
  account, or flagged ``mulig-driftsmiddel`` on a cost account, excluding
  vouchers already linked to ``fixed_asset``.
- ``representasjon_med_fradrag``: merverdiavgiftsloven § 8-3 (1) e (no input
  VAT deduction on representation/bevertning) and skatteloven § 6-21 / FSFIN
  § 6-21 (representation belongs on NS 4102 7350-7369, normally non-deductible).
  Floor: ``se-pa``.
- ``utenlandsk_tjeneste_uten_omvendt_mva``: merverdiavgiftsloven §§ 3-30, 11-3
  (docs/integrations/mva.md): remotely deliverable services bought from abroad
  use reverse-charge service codes ``86``-``89`` (``87``/``89`` also for
  non-VAT-registered businesses above 2 000 kr per quarter).
- ``hva_passer_ikke_konto``: the line's ``hva`` seed defines NS 4102 account
  ranges (:mod:`myntos.domain.analyse.vocabulary`) and the booked account falls
  outside them.
- ``mulig_privat``: skatteloven § 6-1 / § 10-11; cost line flagged
  ``mulig-privat`` by KI.
- ``kundefordring_forfalt``: open customer receivables more than 90 days past
  due as of ``chosen.til`` (:func:`myntos.domain.ledger.statutory.subledger`),
  relevant for follow-up or loss write-off (mval. § 4-7, skatteloven § 6-2).
  Floor: ``se-pa``.
- ``negativ_bank``: end-of-day balance below zero on an asset bank/cash account
  (:func:`myntos.domain.ledger.kontoplan.counts_as_bank` with
  ``AccountType.EIENDEL``; liability credit lines such as ``2390``
  driftskreditt intentionally carry a credit balance and are excluded). Floor:
  ``se-pa``.
- ``stor_endring``: a cost ``hva`` (when KI coverage >= 90 % in both periods)
  or cost account up more than 100 % and more than 10 000 kr against a fully
  covered comparison period.
"""

from __future__ import annotations

import enum
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from myntos.domain.analyse import figures, vocabulary
from myntos.domain.analyse.figures import Period, Side
from myntos.domain.analyse.models import Facet, KiLineTag, KiTag
from myntos.domain.analyse.overview import NOT_A_COST
from myntos.domain.anlegg import rules as anlegg_rules
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.bilag.models import Attachment, VoucherExplanation
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.ledger import kontoplan, statutory, vatstatus
from myntos.domain.ledger.chart import (
    CASH_JOURNAL_ID,
    CLOSING_JOURNAL_ID,
    COUNT_JOURNAL_ID,
    DEPRECIATION_JOURNAL_ID,
    MANUAL_JOURNAL_ID,
    OPENING_JOURNAL_ID,
    SETTLEMENT_JOURNAL_ID,
    WITHDRAWAL_JOURNAL_ID,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.report import group_of
from myntos.domain.mva.codes import MVA_CODES, CodeKind

#: Bumped when deterministic check rules change meaningfully, invalidating old report hashes.
CHECKS_VERSION = 1

ZERO = Decimal("0.00")

# --- Named knobs (docs/analyse.md: every threshold is a named constant) -----------------

#: Window in days for ``mulig_dobbeltforing``.
DUPLICATE_WINDOW_DAYS = 7

#: Days past due for ``kundefordring_forfalt``.
OVERDUE_RECEIVABLE_DAYS = 90

#: Minimum relative and absolute cost increase for ``stor_endring`` (> 100 % and > 10 000 kr).
LARGE_CHANGE_SHARE = Decimal("1.00")
LARGE_CHANGE_KRONER = Decimal("10000.00")

#: Skatteloven § 14-40 threshold before LOV-2023-12-20-98 raised it to 30 000 kr in 2024.
_PRE_2024_CAPITALISATION_LIMIT = Decimal("15000.00")

#: Quarterly threshold for non-VAT-registered buyers of foreign remote services (mval. § 11-3).
UNREGISTERED_FOREIGN_SERVICE_THRESHOLD = Decimal("2000.00")

#: NS 4102 cost ranges where an uncapitalised fixed asset is commonly misbooked.
#: Payroll (5xxx), depreciation (60xx), rent/leases (63xx-64xx), accounting/audit (67xx),
#: telecom (69xx), travel (71xx), advertising (73xx), insurance (75xx) and financial items
#: (8xxx) are deliberately excluded from the amount-only trigger to avoid false positives,
#: while ``flagg=mulig-driftsmiddel`` still catches any cost account outside 60xx and 83-89.
ASSET_CANDIDATE_RANGES: tuple[tuple[int, int], ...] = (
    (6500, 6599),  # Verktøy, inventar og driftsmateriell som ikke skal aktiveres
    (6600, 6699),  # Reparasjon og vedlikehold (påkostning vs vedlikehold)
    (6800, 6899),  # Kontorrekvisita og datautstyr/programvare (6810)
    (7000, 7099),  # Bilkostnader (kjøp av bil/tilhenger ført som kostnad)
    (7790, 7799),  # Annen driftskostnad (samlekonto)
)

#: NS 4102 representation accounts (7350 fradragsberettiget, 7360 ikke fradragsberettiget).
REPRESENTATION_ACCOUNT_RANGE = (7350, 7369)

#: SAF-T standard VAT codes that carry an input VAT deduction (mva.md / domain/mva/codes.py).
DEDUCTIBLE_INPUT_TAX_CODES: frozenset[str] = frozenset(
    code
    for code, spec in MVA_CODES.items()
    if spec.kind is CodeKind.INNGAAENDE or (spec.kind is CodeKind.OMVENDT and spec.deductible)
)

#: SAF-T standard VAT codes for reverse-charge VAT on services purchased from abroad.
REVERSE_CHARGE_SERVICE_CODES: frozenset[str] = frozenset({"86", "87", "88", "89"})

#: Accounts excluded from P&L checks (tax cost and result disposition, 83-89).
_AFTER_THE_RESULT = frozenset({"skattekostnad", "disponering"})

#: Journals excluded from operational duplicate checks.
_NON_OPERATIONAL_JOURNALS = (
    OPENING_JOURNAL_ID,
    CLOSING_JOURNAL_ID,
    DEPRECIATION_JOURNAL_ID,
    SETTLEMENT_JOURNAL_ID,
    COUNT_JOURNAL_ID,
    WITHDRAWAL_JOURNAL_ID,
)

#: Maximum vouchers listed on an aggregated finding (negative bank episode, large change).
MAX_VOUCHERS_PER_FINDING = 5


class Severity(enum.StrEnum):
    """Severity of a KI-revisor finding (docs/analyse.md)."""

    VIKTIG = "viktig"
    SE_PA = "se-pa"
    TROLIG_OK = "trolig-ok"


SEVERITY_RANK: dict[Severity, int] = {
    Severity.TROLIG_OK: 0,
    Severity.SE_PA: 1,
    Severity.VIKTIG: 2,
}

#: Bokmål fallback titles per check code, used both for deterministic fallbacks
#: and for listing dismissals that were already excluded before a run started.
CHECK_LABELS: dict[str, str] = {
    "bilag_uten_dokument": "Bilag uten vedlegg eller forklaring",
    "mulig_dobbeltforing": "Mulig dobbeltføring",
    "kostnad_kan_vaere_driftsmiddel": "Kostnad som kan være driftsmiddel",
    "representasjon_med_fradrag": "Representasjon med mulig feil fradrag eller konto",
    "utenlandsk_tjeneste_uten_omvendt_mva": "Utenlandsk tjeneste uten omvendt mva",
    "hva_passer_ikke_konto": "Konto passer kanskje ikke med innholdet",
    "mulig_privat": "Mulig privat utgift",
    "kundefordring_forfalt": "Kundefordring forfalt over 90 dager",
    "negativ_bank": "Negativ saldo på bank- eller kassekonto",
    "stor_endring": "Stor kostnadsøkning mot sammenligningsperioden",
}

ALL_CHECK_CODES: frozenset[str] = frozenset(CHECK_LABELS)


@dataclass(frozen=True)
class CheckFinding:
    """One deterministic finding from the books, before the model explains it."""

    code: str
    #: Stable key identifying the voucher, pair, account, receivable or category.
    subject: str
    #: Floor the model may never lower (e.g. ``se-pa`` for missing documentation).
    min_severity: Severity
    voucher_ids: tuple[str, ...]
    transaction_pks: tuple[int, ...]
    #: Compact deterministic facts sent in the data block for the model to explain.
    facts: dict[str, Any]
    #: Plain bokmål fallbacks if the model omits this finding from its JSON response.
    fallback_title: str
    fallback_explanation: str
    fallback_action: str


# --- Small helpers ----------------------------------------------------------------------


def _kr(amount: Decimal) -> int:
    return int(amount.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _kr_str(amount: Decimal) -> str:
    return f"{_kr(amount):,}".replace(",", " ") + " kr"


def _still_stands() -> Any:
    """True for a voucher that is neither a reversal nor reversed by another voucher."""
    reversal = aliased(Transaction, name="revisor_cancelling_tx")
    return and_(
        Transaction.reverses_transaction_pk.is_(None),
        ~select(reversal.id).where(reversal.reverses_transaction_pk == Transaction.id).exists(),
    )


def _is_operational_pnl(account: Account) -> bool:
    if account.account_type not in (AccountType.INNTEKT, AccountType.KOSTNAD):
        return False
    return group_of(account.account_number, account.account_type).key not in _AFTER_THE_RESULT


def _account_int(account_number: str) -> int | None:
    stripped = account_number.strip()
    return int(stripped) if stripped.isdigit() else None


def _in_ranges(number: int | None, ranges: tuple[tuple[int, int], ...]) -> bool:
    return number is not None and any(lo <= number <= hi for lo, hi in ranges)


def _capitalisation_limit(year: int) -> Decimal:
    year_rules = anlegg_rules.rules_for(year)
    return (
        year_rules.capitalisation_limit
        if year_rules is not None
        else _PRE_2024_CAPITALISATION_LIMIT
    )


def _line_natural_amount(line: TransactionLine, account_type: AccountType) -> Decimal:
    debit = line.debit or ZERO
    credit = line.credit or ZERO
    if account_type is AccountType.KOSTNAD:
        return (debit - credit).quantize(Decimal("0.01"))
    return (credit - debit).quantize(Decimal("0.01"))


def _voucher_subject(journal_id: str, transaction_id: str) -> str:
    return f"bilag:{journal_id}:{transaction_id}"[:128]


async def _load_standing_vouchers(
    db: AsyncSession,
    company_id: int,
    fra: date,
    til: date,
    *,
    journals: tuple[str, ...] | None = None,
    exclude_journals: tuple[str, ...] = (OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID),
) -> list[Transaction]:
    """Load posted, non-reversed vouchers in ``fra..til`` with lines, accounts, parties and VAT."""
    query = (
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company_id,
            Transaction.posted_at.is_not(None),
            _still_stands(),
            Transaction.transaction_date >= fra,
            Transaction.transaction_date <= til,
        )
        .options(
            selectinload(Transaction.journal),
            selectinload(Transaction.lines).selectinload(TransactionLine.account),
            selectinload(Transaction.lines).selectinload(TransactionLine.party),
            selectinload(Transaction.lines).selectinload(TransactionLine.tax_code),
        )
        .order_by(Transaction.transaction_date.asc(), Transaction.id.asc())
    )
    if journals is not None:
        query = query.where(Journal.journal_id.in_(journals))
    elif exclude_journals:
        query = query.where(Journal.journal_id.not_in(exclude_journals))
    return list((await db.scalars(query)).all())


async def _load_line_tags(
    db: AsyncSession, company_id: int, transaction_pks: list[int]
) -> dict[int, list[vocabulary.Tag]]:
    """Map ``line_pk -> resolved Tag list`` for this company's vouchers (merges followed)."""
    if not transaction_pks:
        return {}
    vocab_rows = await vocabulary.load(db, company_id)
    if not vocab_rows:
        return {}
    resolved = vocabulary.resolved(vocab_rows)
    rows = (
        await db.execute(
            select(KiLineTag.line_pk, KiLineTag.tag_id)
            .join(KiTag, KiTag.id == KiLineTag.tag_id)
            .where(
                KiLineTag.company_id == company_id,
                KiTag.company_id == company_id,
                KiLineTag.transaction_pk.in_(transaction_pks),
            )
        )
    ).all()
    by_line: dict[int, list[vocabulary.Tag]] = defaultdict(list)
    for line_pk, tag_id in rows:
        tag = resolved.get(tag_id)
        if tag is not None:
            by_line[line_pk].append(tag)
    return by_line


# --- Check 1: bilag_uten_dokument -------------------------------------------------------


async def check_bilag_uten_dokument(
    db: AsyncSession, *, company: Company, chosen: Period
) -> list[CheckFinding]:
    """Standing KONTANT/MANUELT income/cost vouchers with neither attachment nor explanation."""
    vouchers = await _load_standing_vouchers(
        db,
        company.id,
        chosen.fra,
        chosen.til,
        journals=(CASH_JOURNAL_ID, MANUAL_JOURNAL_ID),
    )
    candidates = [tx for tx in vouchers if any(_is_operational_pnl(ln.account) for ln in tx.lines)]
    if not candidates:
        return []

    pks = [tx.id for tx in candidates]
    with_attachment = set(
        (
            await db.scalars(
                select(Attachment.transaction_pk).where(
                    Attachment.company_id == company.id,
                    Attachment.transaction_pk.in_(pks),
                )
            )
        ).all()
    )
    with_explanation = set(
        (
            await db.scalars(
                select(VoucherExplanation.transaction_pk).where(
                    VoucherExplanation.company_id == company.id,
                    VoucherExplanation.transaction_pk.in_(pks),
                )
            )
        ).all()
    )

    findings: list[CheckFinding] = []
    for tx in candidates:
        if tx.id in with_attachment or tx.id in with_explanation:
            continue
        gross = sum((ln.debit or ZERO for ln in tx.lines), ZERO)
        subject = _voucher_subject(tx.journal.journal_id, tx.transaction_id)
        findings.append(
            CheckFinding(
                code="bilag_uten_dokument",
                subject=subject,
                min_severity=Severity.SE_PA,
                voucher_ids=(tx.transaction_id,),
                transaction_pks=(tx.id,),
                facts={
                    "bilag": tx.transaction_id,
                    "journal": tx.journal.journal_id,
                    "dato": tx.transaction_date.isoformat(),
                    "belop": _kr(gross),
                    "beskrivelse": tx.description,
                },
                fallback_title=f"Bilag {tx.transaction_id} mangler vedlegg eller forklaring",
                fallback_explanation=(
                    f"Bilag {tx.transaction_id} ({tx.transaction_date.isoformat()}, "
                    f"{_kr_str(gross)}) er ført i {tx.journal.journal_id} uten lastet opp "
                    "dokument og uten skriftlig forklaring. Bokføringsloven krever "
                    "dokumentasjon for hver bokført opplysning."
                ),
                fallback_action=(
                    "Last opp kvittering eller faktura på bilaget under Betaling, "
                    "eller dokumenter grunnlaget for føringen."
                ),
            )
        )
    return findings


# --- Check 2: mulig_dobbeltforing -------------------------------------------------------


async def check_mulig_dobbeltforing(
    db: AsyncSession, *, company: Company, chosen: Period
) -> list[CheckFinding]:
    """Same counterparty (party or motpart tag), same side, same gross amount within 7 days."""
    window_start = chosen.fra - timedelta(days=DUPLICATE_WINDOW_DAYS)
    vouchers = await _load_standing_vouchers(
        db,
        company.id,
        window_start,
        chosen.til,
        exclude_journals=_NON_OPERATIONAL_JOURNALS,
    )
    candidates = [tx for tx in vouchers if any(_is_operational_pnl(ln.account) for ln in tx.lines)]
    if len(candidates) < 2:
        return []

    tags_by_line: dict[int, list[vocabulary.Tag]] = (
        await _load_line_tags(db, company.id, [tx.id for tx in candidates])
        if company.ki_enabled
        else {}
    )

    groups: dict[tuple[str, str, Decimal], list[tuple[Transaction, str]]] = defaultdict(list)
    for tx in candidates:
        gross = sum((ln.debit or ZERO for ln in tx.lines), ZERO).quantize(Decimal("0.01"))
        if gross <= ZERO:
            continue
        # Counterparty: books' own party first, else KI's motpart tag (rule 3).
        party = next((ln.party for ln in tx.lines if ln.party is not None), None)
        cp_key: str | None = None
        cp_label = ""
        if party is not None:
            cp_key = f"party:{party.id}"
            cp_label = party.name
        elif company.ki_enabled:
            for ln in tx.lines:
                motpart = next(
                    (t for t in tags_by_line.get(ln.id, ()) if t.facet == Facet.MOTPART.value),
                    None,
                )
                if motpart is not None:
                    cp_key = f"motpart:{motpart.slug}"
                    cp_label = motpart.label
                    break
        if cp_key is None:
            continue

        # Distinguish purchases from refunds and income from credit notes.
        cost_net = sum(
            (
                _line_natural_amount(ln, AccountType.KOSTNAD)
                for ln in tx.lines
                if _is_operational_pnl(ln.account)
                and ln.account.account_type is AccountType.KOSTNAD
            ),
            ZERO,
        )
        inc_net = sum(
            (
                _line_natural_amount(ln, AccountType.INNTEKT)
                for ln in tx.lines
                if _is_operational_pnl(ln.account)
                and ln.account.account_type is AccountType.INNTEKT
            ),
            ZERO,
        )
        if cost_net > ZERO:
            side_sig = "kostnad_pos"
        elif cost_net < ZERO:
            side_sig = "kostnad_neg"
        elif inc_net > ZERO:
            side_sig = "inntekt_pos"
        elif inc_net < ZERO:
            side_sig = "inntekt_neg"
        else:
            continue
        groups[(cp_key, side_sig, gross)].append((tx, cp_label))

    findings: list[CheckFinding] = []
    for (_, _, gross), entries in groups.items():
        if len(entries) < 2:
            continue
        entries.sort(key=lambda pair: (pair[0].transaction_date, pair[0].id))
        for idx in range(1, len(entries)):
            prev_tx, cp_label = entries[idx - 1]
            curr_tx, _ = entries[idx]
            days = (curr_tx.transaction_date - prev_tx.transaction_date).days
            if days > DUPLICATE_WINDOW_DAYS:
                continue
            # At least one of the pair must fall inside the reviewed period.
            if not (
                chosen.fra <= curr_tx.transaction_date <= chosen.til
                or chosen.fra <= prev_tx.transaction_date <= chosen.til
            ):
                continue
            subject = (
                f"par:{prev_tx.journal.journal_id}:{prev_tx.transaction_id}|"
                f"{curr_tx.journal.journal_id}:{curr_tx.transaction_id}"
            )[:128]
            findings.append(
                CheckFinding(
                    code="mulig_dobbeltforing",
                    subject=subject,
                    min_severity=Severity.TROLIG_OK,
                    voucher_ids=(prev_tx.transaction_id, curr_tx.transaction_id),
                    transaction_pks=(prev_tx.id, curr_tx.id),
                    facts={
                        "motpart": cp_label,
                        "belop": _kr(gross),
                        "dager_mellom": days,
                        "bilag_1": prev_tx.transaction_id,
                        "dato_1": prev_tx.transaction_date.isoformat(),
                        "bilag_2": curr_tx.transaction_id,
                        "dato_2": curr_tx.transaction_date.isoformat(),
                    },
                    fallback_title=(f"Mulig dobbeltføring mot {cp_label} ({_kr_str(gross)})"),
                    fallback_explanation=(
                        f"Bilag {prev_tx.transaction_id} "
                        f"({prev_tx.transaction_date.isoformat()}) "
                        f"og bilag {curr_tx.transaction_id} "
                        f"({curr_tx.transaction_date.isoformat()}) "
                        f"har samme motpart ({cp_label}) og samme bruttobeløp ({_kr_str(gross)}) "
                        f"med {days} dagers mellomrom."
                    ),
                    fallback_action=(
                        "Kontroller om dette er to ulike kjøp eller fakturaer. "
                        "Hvis samme post er ført to ganger, reverser det ene bilaget."
                    ),
                )
            )
    return findings


# --- Check 3: kostnad_kan_vaere_driftsmiddel --------------------------------------------


async def check_kostnad_kan_vaere_driftsmiddel(
    db: AsyncSession, *, company: Company, chosen: Period
) -> list[CheckFinding]:
    """Cost line at/above skatteloven § 14-40 threshold on asset-like account, or flagged."""
    vouchers = await _load_standing_vouchers(
        db,
        company.id,
        chosen.fra,
        chosen.til,
        exclude_journals=_NON_OPERATIONAL_JOURNALS,
    )
    if not vouchers:
        return []

    pks = [tx.id for tx in vouchers]
    registered_pks = set(
        (
            await db.scalars(
                select(FixedAsset.transaction_pk).where(
                    FixedAsset.company_id == company.id,
                    FixedAsset.transaction_pk.in_(pks),
                )
            )
        ).all()
    )
    tags_by_line: dict[int, list[vocabulary.Tag]] = (
        await _load_line_tags(db, company.id, pks) if company.ki_enabled else {}
    )

    findings: list[CheckFinding] = []
    for tx in vouchers:
        if tx.id in registered_pks:
            continue
        limit = _capitalisation_limit(tx.transaction_date.year)
        triggered: list[tuple[TransactionLine, Decimal, bool]] = []
        for ln in tx.lines:
            if ln.account.account_type is not AccountType.KOSTNAD:
                continue
            if not _is_operational_pnl(ln.account):
                continue
            acc_num = _account_int(ln.account.account_number)
            # Depreciation accounts (6000-6099) are already fixed-asset depreciation.
            if acc_num is not None and 6000 <= acc_num <= 6099:
                continue
            amount = _line_natural_amount(ln, AccountType.KOSTNAD)
            if amount <= ZERO:
                continue
            flagged = company.ki_enabled and any(
                t.facet == Facet.FLAGG.value and t.slug == "mulig-driftsmiddel"
                for t in tags_by_line.get(ln.id, ())
            )
            above_limit = amount >= limit and _in_ranges(acc_num, ASSET_CANDIDATE_RANGES)
            if above_limit or flagged:
                triggered.append((ln, amount, flagged))
        if not triggered:
            continue
        largest_line, largest_amt, any_flagged = max(triggered, key=lambda item: item[1])
        any_above_limit = any(amt >= limit for _, amt, _ in triggered)
        subject = _voucher_subject(tx.journal.journal_id, tx.transaction_id)
        findings.append(
            CheckFinding(
                code="kostnad_kan_vaere_driftsmiddel",
                subject=subject,
                min_severity=Severity.SE_PA if any_above_limit else Severity.TROLIG_OK,
                voucher_ids=(tx.transaction_id,),
                transaction_pks=(tx.id,),
                facts={
                    "bilag": tx.transaction_id,
                    "dato": tx.transaction_date.isoformat(),
                    "konto": (
                        f"{largest_line.account.account_number} {largest_line.account.description}"
                    ),
                    "belop_eks_mva": _kr(largest_amt),
                    "belopsgrense": _kr(limit),
                    "merket_driftsmiddel": any_flagged,
                },
                fallback_title=(
                    f"Kostnad på {_kr_str(largest_amt)} i bilag {tx.transaction_id} "
                    "kan være driftsmiddel"
                ),
                fallback_explanation=(
                    f"Bilag {tx.transaction_id} har en kostnad på {_kr_str(largest_amt)} "
                    f"på konto {largest_line.account.account_number} "
                    f"({largest_line.account.description}). Etter skatteloven § 14-40 skal "
                    f"kjøp på {_kr_str(limit)} eller mer med varighet på minst tre år "
                    "normalt føres som driftsmiddel og avskrives over tid."
                ),
                fallback_action=(
                    "Vurder om dette er et varig driftsmiddel. Hvis ja, reverser "
                    "kostnadsføringen, før kjøpet på en anleggskonto (for eksempel 1250) "
                    "og legg det inn i Anleggsregisteret."
                ),
            )
        )
    return findings


# --- Check 4: representasjon_med_fradrag ------------------------------------------------


async def check_representasjon_med_fradrag(
    db: AsyncSession, *, company: Company, chosen: Period
) -> list[CheckFinding]:
    """Lines flagged ``representasjon`` with deducted input VAT or outside 7350-7369."""
    if not company.ki_enabled:
        return []
    vouchers = await _load_standing_vouchers(db, company.id, chosen.fra, chosen.til)
    if not vouchers:
        return []
    tags_by_line = await _load_line_tags(db, company.id, [tx.id for tx in vouchers])

    findings: list[CheckFinding] = []
    for tx in vouchers:
        bad_lines: list[tuple[TransactionLine, Decimal, bool, bool]] = []
        for ln in tx.lines:
            if ln.account.account_type is not AccountType.KOSTNAD:
                continue
            amount = _line_natural_amount(ln, AccountType.KOSTNAD)
            if amount <= ZERO:
                continue
            is_rep = any(
                t.facet == Facet.FLAGG.value and t.slug == "representasjon"
                for t in tags_by_line.get(ln.id, ())
            )
            if not is_rep:
                continue
            std_code = ln.tax_code.standard_tax_code if ln.tax_code is not None else None
            deducted_vat = std_code in DEDUCTIBLE_INPUT_TAX_CODES and (
                (ln.debit_tax_amount or ZERO) > ZERO or (ln.tax_rate or ZERO) > ZERO
            )
            acc_num = _account_int(ln.account.account_number)
            wrong_account = not (
                acc_num is not None
                and REPRESENTATION_ACCOUNT_RANGE[0] <= acc_num <= REPRESENTATION_ACCOUNT_RANGE[1]
            )
            if deducted_vat or wrong_account:
                bad_lines.append((ln, amount, deducted_vat, wrong_account))
        if not bad_lines:
            continue
        ln, amount, deducted_vat, wrong_account = bad_lines[0]
        std_code = ln.tax_code.standard_tax_code if ln.tax_code is not None else "0"
        subject = _voucher_subject(tx.journal.journal_id, tx.transaction_id)
        findings.append(
            CheckFinding(
                code="representasjon_med_fradrag",
                subject=subject,
                min_severity=Severity.SE_PA,
                voucher_ids=(tx.transaction_id,),
                transaction_pks=(tx.id,),
                facts={
                    "bilag": tx.transaction_id,
                    "dato": tx.transaction_date.isoformat(),
                    "konto": f"{ln.account.account_number} {ln.account.description}",
                    "belop": _kr(amount),
                    "mva_kode": std_code,
                    "mva_fradrag": deducted_vat,
                    "feil_konto": wrong_account,
                },
                fallback_title=f"Mulig representasjon med fradrag i bilag {tx.transaction_id}",
                fallback_explanation=(
                    f"Bilag {tx.transaction_id} er merket som representasjon, ført på konto "
                    f"{ln.account.account_number} med mva-kode {std_code}. Etter "
                    "merverdiavgiftsloven § 8-3 er det ikke fradrag for inngående mva på "
                    "representasjon og bevertning, og skattemessig hører slike kostnader "
                    "normalt på konto 7350 eller 7360."
                ),
                fallback_action=(
                    "Sjekk om utgiften er representasjon. Hvis ja, korriger bilaget til "
                    "mva-kode 0 (uten mva-fradrag) og riktig representasjonskonto "
                    "(7350 eller 7360)."
                ),
            )
        )
    return findings


# --- Check 5: utenlandsk_tjeneste_uten_omvendt_mva --------------------------------------


async def check_utenlandsk_tjeneste_uten_omvendt_mva(
    db: AsyncSession, *, company: Company, chosen: Period
) -> list[CheckFinding]:
    """Lines flagged ``utenlandsk-tjeneste`` without reverse-charge service codes 86-89."""
    if not company.ki_enabled:
        return []
    vouchers = await _load_standing_vouchers(db, company.id, chosen.fra, chosen.til)
    if not vouchers:
        return []
    tags_by_line = await _load_line_tags(db, company.id, [tx.id for tx in vouchers])

    findings: list[CheckFinding] = []
    for tx in vouchers:
        bad_lines: list[tuple[TransactionLine, Decimal]] = []
        for ln in tx.lines:
            if ln.account.account_type is not AccountType.KOSTNAD:
                continue
            amount = _line_natural_amount(ln, AccountType.KOSTNAD)
            if amount <= ZERO:
                continue
            is_foreign = any(
                t.facet == Facet.FLAGG.value and t.slug == "utenlandsk-tjeneste"
                for t in tags_by_line.get(ln.id, ())
            )
            if not is_foreign:
                continue
            std_code = ln.tax_code.standard_tax_code if ln.tax_code is not None else None
            if std_code not in REVERSE_CHARGE_SERVICE_CODES:
                bad_lines.append((ln, amount))
        if not bad_lines:
            continue
        ln, amount = bad_lines[0]
        std_code = ln.tax_code.standard_tax_code if ln.tax_code is not None else "0"
        registered = vatstatus.registered_on(company, tx.transaction_date)
        # Non-registered businesses only owe reverse-charge VAT on foreign remote services
        # when quarterly purchases exceed 2 000 kr (mval. § 11-3).
        floor = (
            Severity.SE_PA
            if registered or amount > UNREGISTERED_FOREIGN_SERVICE_THRESHOLD
            else Severity.TROLIG_OK
        )
        subject = _voucher_subject(tx.journal.journal_id, tx.transaction_id)
        findings.append(
            CheckFinding(
                code="utenlandsk_tjeneste_uten_omvendt_mva",
                subject=subject,
                min_severity=floor,
                voucher_ids=(tx.transaction_id,),
                transaction_pks=(tx.id,),
                facts={
                    "bilag": tx.transaction_id,
                    "dato": tx.transaction_date.isoformat(),
                    "konto": f"{ln.account.account_number} {ln.account.description}",
                    "belop": _kr(amount),
                    "mva_kode": std_code,
                    "mva_registrert": registered,
                },
                fallback_title=f"Utenlandsk tjeneste uten omvendt mva i bilag {tx.transaction_id}",
                fallback_explanation=(
                    f"Bilag {tx.transaction_id} er merket som tjeneste kjøpt fra utlandet, "
                    f"men er ført med mva-kode {std_code}. Fjernleverbare tjenester fra "
                    "utlandet skal normalt føres med omvendt avgiftsplikt (mva-kode 86 eller "
                    "87, eventuelt 88 eller 89 for lav sats)."
                ),
                fallback_action=(
                    "Sjekk om leverandøren er utenlandsk og tjenesten er mva-pliktig i Norge. "
                    "Hvis ja, korriger bilaget til mva-kode 86 (med fradragsrett) eller 87 "
                    "(uten fradragsrett)."
                ),
            )
        )
    return findings


# --- Check 6: hva_passer_ikke_konto -----------------------------------------------------


async def check_hva_passer_ikke_konto(
    db: AsyncSession, *, company: Company, chosen: Period
) -> list[CheckFinding]:
    """Line's ``hva`` seed defines NS 4102 account ranges and the line's account is outside."""
    if not company.ki_enabled:
        return []
    vouchers = await _load_standing_vouchers(db, company.id, chosen.fra, chosen.til)
    if not vouchers:
        return []
    tags_by_line = await _load_line_tags(db, company.id, [tx.id for tx in vouchers])

    findings: list[CheckFinding] = []
    seen_subjects: set[str] = set()
    for tx in vouchers:
        for ln in tx.lines:
            if not _is_operational_pnl(ln.account):
                continue
            amount = _line_natural_amount(ln, ln.account.account_type)
            if amount == ZERO:
                continue
            acc_num = _account_int(ln.account.account_number)
            if acc_num is None:
                continue
            hva_tag = next(
                (t for t in tags_by_line.get(ln.id, ()) if t.facet == Facet.HVA.value),
                None,
            )
            if hva_tag is None:
                continue
            known = vocabulary.seed(Facet.HVA, hva_tag.slug)
            if known is None or not known.accounts:
                continue
            if _in_ranges(acc_num, known.accounts):
                continue
            subject = (
                f"bilag:{tx.journal.journal_id}:{tx.transaction_id}:"
                f"konto:{ln.account.account_number}"
            )[:128]
            if subject in seen_subjects:
                continue
            seen_subjects.add(subject)
            ranges_text = ", ".join(
                f"{lo}" if lo == hi else f"{lo}-{hi}" for lo, hi in known.accounts
            )
            findings.append(
                CheckFinding(
                    code="hva_passer_ikke_konto",
                    subject=subject,
                    min_severity=Severity.TROLIG_OK,
                    voucher_ids=(tx.transaction_id,),
                    transaction_pks=(tx.id,),
                    facts={
                        "bilag": tx.transaction_id,
                        "dato": tx.transaction_date.isoformat(),
                        "konto": f"{ln.account.account_number} {ln.account.description}",
                        "hva": known.label,
                        "forventet_konto": ranges_text,
                        "belop": _kr(amount),
                    },
                    fallback_title=(
                        f"Konto {ln.account.account_number} passer kanskje ikke med «{known.label}»"
                    ),
                    fallback_explanation=(
                        f"Bilag {tx.transaction_id} er lest som «{known.label}», men er ført på "
                        f"konto {ln.account.account_number} ({ln.account.description}). "
                        f"Slike poster ligger normalt på konto {ranges_text}."
                    ),
                    fallback_action=(
                        "Sjekk om bilaget er ført på riktig konto. Hvis kontoen er bevisst "
                        "valgt, kan du avvise funnet."
                    ),
                )
            )
    return findings


# --- Check 7: mulig_privat --------------------------------------------------------------


async def check_mulig_privat(
    db: AsyncSession, *, company: Company, chosen: Period
) -> list[CheckFinding]:
    """Cost lines flagged ``mulig-privat`` by KI."""
    if not company.ki_enabled:
        return []
    vouchers = await _load_standing_vouchers(db, company.id, chosen.fra, chosen.til)
    if not vouchers:
        return []
    tags_by_line = await _load_line_tags(db, company.id, [tx.id for tx in vouchers])

    findings: list[CheckFinding] = []
    for tx in vouchers:
        flagged_lines = [
            (ln, _line_natural_amount(ln, AccountType.KOSTNAD))
            for ln in tx.lines
            if ln.account.account_type is AccountType.KOSTNAD
            and _line_natural_amount(ln, AccountType.KOSTNAD) > ZERO
            and any(
                t.facet == Facet.FLAGG.value and t.slug == "mulig-privat"
                for t in tags_by_line.get(ln.id, ())
            )
        ]
        if not flagged_lines:
            continue
        ln, amount = max(flagged_lines, key=lambda pair: pair[1])
        subject = _voucher_subject(tx.journal.journal_id, tx.transaction_id)
        findings.append(
            CheckFinding(
                code="mulig_privat",
                subject=subject,
                min_severity=Severity.TROLIG_OK,
                voucher_ids=(tx.transaction_id,),
                transaction_pks=(tx.id,),
                facts={
                    "bilag": tx.transaction_id,
                    "dato": tx.transaction_date.isoformat(),
                    "konto": f"{ln.account.account_number} {ln.account.description}",
                    "belop": _kr(amount),
                    "organisasjonsform": company.organisation_form,
                },
                fallback_title=f"Mulig privat utgift i bilag {tx.transaction_id}",
                fallback_explanation=(
                    f"Bilag {tx.transaction_id} ({_kr_str(amount)} på konto "
                    f"{ln.account.account_number} {ln.account.description}) kan se ut som en "
                    "privat utgift. Private utgifter gir ikke skatte- eller mva-fradrag."
                ),
                fallback_action=(
                    "Bekreft at kjøpet gjelder virksomheten. Hvis det var privat, korriger "
                    "bilaget mot privatkonto eller tilbakebetaling fra eier."
                ),
            )
        )
    return findings


# --- Check 8: kundefordring_forfalt -----------------------------------------------------


async def check_kundefordring_forfalt(
    db: AsyncSession, *, company: Company, chosen: Period
) -> list[CheckFinding]:
    """Open customer receivables more than 90 days past due as of ``chosen.til``."""
    sub = await statutory.subledger(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        as_of=chosen.til,
        period_start=chosen.fra,
    )
    overdue: list[tuple[statutory.SubledgerPartyRow, statutory.OpenItem]] = []
    for row in sub.parties:
        for item in row.open_items:
            if item.amount > ZERO and item.days_overdue > OVERDUE_RECEIVABLE_DAYS:
                overdue.append((row, item))
    if not overdue:
        return []

    # Resolve voucher references back to gl_transaction for direct /bilag/ links.
    invoice_numbers = {
        item.reference.removeprefix("Faktura ").strip()
        for _, item in overdue
        if item.reference.startswith("Faktura ")
    }
    doc_voucher: dict[str, tuple[str, int]] = {}
    if invoice_numbers:
        rows = (
            await db.execute(
                select(SalesDocument.document_number, Transaction.transaction_id, Transaction.id)
                .join(Transaction, Transaction.id == SalesDocument.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    SalesDocument.company_id == company.id,
                    Journal.company_id == company.id,
                    SalesDocument.document_number.in_(invoice_numbers),
                )
            )
        ).all()
        for doc_no, tx_id, tx_pk in rows:
            if doc_no is not None:
                doc_voucher[doc_no] = (tx_id, tx_pk)

    unlinked_refs = {
        item.reference for _, item in overdue if not item.reference.startswith("Faktura ")
    }
    ref_voucher: dict[str, tuple[str, int]] = {}
    if unlinked_refs:
        tx_rows = (
            await db.execute(
                select(Transaction.transaction_id, Transaction.id)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.transaction_id.in_(unlinked_refs),
                )
            )
        ).all()
        for tx_id, tx_pk in tx_rows:
            ref_voucher[tx_id] = (tx_id, tx_pk)

    findings: list[CheckFinding] = []
    for row, item in overdue:
        resolved: tuple[str, int] | None = None
        if item.reference.startswith("Faktura "):
            resolved = doc_voucher.get(item.reference.removeprefix("Faktura ").strip())
        else:
            resolved = ref_voucher.get(item.reference)
        voucher_ids = (resolved[0],) if resolved is not None else ()
        tx_pks = (resolved[1],) if resolved is not None else ()
        subject = f"fordring:{row.party_pk}:{item.reference}"[:128]
        findings.append(
            CheckFinding(
                code="kundefordring_forfalt",
                subject=subject,
                min_severity=Severity.SE_PA,
                voucher_ids=voucher_ids,
                transaction_pks=tx_pks,
                facts={
                    "kunde": row.name,
                    "referanse": item.reference,
                    "forfallsdato": item.due_date.isoformat(),
                    "dager_forfalt": item.days_overdue,
                    "utestaende": _kr(item.amount),
                    "bilag": voucher_ids[0] if voucher_ids else None,
                },
                fallback_title=(
                    f"{item.reference} til {row.name} er forfalt med {item.days_overdue} dager"
                ),
                fallback_explanation=(
                    f"Kundefordringen {item.reference} mot {row.name} på {_kr_str(item.amount)} "
                    f"forfalt {item.due_date.isoformat()} ({item.days_overdue} dager siden) "
                    "og står fortsatt åpen på 1500."
                ),
                fallback_action=(
                    "Sjekk om kunden har betalt uten at innbetalingen er koblet mot fakturaen, "
                    "følg opp betalingen, eller vurder kreditnota eller tap på krav."
                ),
            )
        )
    return findings


# --- Check 9: negativ_bank --------------------------------------------------------------


async def check_negativ_bank(
    db: AsyncSession, *, company: Company, chosen: Period
) -> list[CheckFinding]:
    """Asset bank/cash accounts whose end-of-day balance drops below zero in ``chosen``."""
    # Only asset bank/cash accounts (1900, 1920, or custom asset bank accounts marked
    # is_bank_account). Liability overdraft accounts (e.g. 2390 driftskreditt) intentionally
    # carry a credit balance and must not be flagged as negative bank balances.
    accounts = list(
        (
            await db.scalars(
                select(Account)
                .where(
                    Account.company_id == company.id,
                    Account.account_type == AccountType.EIENDEL,
                    kontoplan.bank_accounts_clause(),
                )
                .order_by(Account.account_number)
            )
        ).all()
    )
    if not accounts:
        return []
    acc_ids = [a.id for a in accounts]

    # Opening balance before chosen.fra (all earlier posted lines plus IB on chosen.fra).
    opening: dict[int, Decimal] = dict.fromkeys(acc_ids, ZERO)
    prior_rows = (
        await db.execute(
            select(
                TransactionLine.account_id,
                TransactionLine.debit,
                TransactionLine.credit,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                TransactionLine.account_id.in_(acc_ids),
                (Transaction.transaction_date < chosen.fra)
                | (
                    (Journal.journal_id == OPENING_JOURNAL_ID)
                    & (Transaction.transaction_date == chosen.fra)
                ),
            )
        )
    ).all()
    for account_id, debit, credit in prior_rows:
        opening[account_id] += (debit or ZERO) - (credit or ZERO)

    # All posted lines in chosen.fra..chosen.til (excluding IB on chosen.fra).
    period_rows = (
        await db.execute(
            select(
                TransactionLine.account_id,
                Transaction.transaction_date,
                Transaction.id,
                Transaction.transaction_id,
                TransactionLine.debit,
                TransactionLine.credit,
                Transaction.reverses_transaction_pk,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                TransactionLine.account_id.in_(acc_ids),
                Transaction.transaction_date >= chosen.fra,
                Transaction.transaction_date <= chosen.til,
                ~(
                    (Journal.journal_id == OPENING_JOURNAL_ID)
                    & (Transaction.transaction_date == chosen.fra)
                ),
            )
            .order_by(Transaction.transaction_date.asc(), Transaction.id.asc())
        )
    ).all()

    by_account_day: dict[int, dict[date, list[tuple[int, str, Decimal, Decimal]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for account_id, tx_date, tx_pk, tx_id, debit, credit, _ in period_rows:
        by_account_day[account_id][tx_date].append((tx_pk, tx_id, debit or ZERO, credit or ZERO))

    findings: list[CheckFinding] = []
    for account in accounts:
        bal = opening[account.id]
        day_map = by_account_day.get(account.id, {})
        dates = sorted(day_map)

        # Group contiguous negative days into one episode per drop below zero.
        in_episode = False
        ep_start: date | None = None
        ep_lowest = ZERO
        ep_lowest_date: date | None = None
        ep_days = 0
        ep_vouchers: list[tuple[str, int]] = []

        def flush_episode(acc: Account) -> None:
            nonlocal in_episode, ep_start, ep_lowest, ep_lowest_date, ep_days, ep_vouchers
            if not in_episode or ep_start is None or ep_lowest_date is None:
                return
            unique_vouchers: list[tuple[str, int]] = []
            seen_pks: set[int] = set()
            for vid, pk in ep_vouchers:
                if pk not in seen_pks:
                    seen_pks.add(pk)
                    unique_vouchers.append((vid, pk))
            unique_vouchers = unique_vouchers[:MAX_VOUCHERS_PER_FINDING]
            subject = f"bank:{acc.account_number}:{ep_start.isoformat()}"[:128]
            findings.append(
                CheckFinding(
                    code="negativ_bank",
                    subject=subject,
                    min_severity=Severity.SE_PA,
                    voucher_ids=tuple(v for v, _ in unique_vouchers),
                    transaction_pks=tuple(pk for _, pk in unique_vouchers),
                    facts={
                        "konto": f"{acc.account_number} {acc.description}",
                        "fra_dato": ep_start.isoformat(),
                        "laveste_saldo": _kr(ep_lowest),
                        "laveste_dato": ep_lowest_date.isoformat(),
                        "antall_bevegelsesdager_under_null": ep_days,
                    },
                    fallback_title=(
                        f"Negativ saldo på {acc.account_number} {acc.description} "
                        f"fra {ep_start.isoformat()}"
                    ),
                    fallback_explanation=(
                        f"Konto {acc.account_number} ({acc.description}) hadde negativ "
                        f"dagsaldo fra {ep_start.isoformat()}, med laveste saldo "
                        f"{_kr_str(ep_lowest)} den {ep_lowest_date.isoformat()}. Dette skyldes "
                        "ofte manglende inngående balanse, uregistrerte innbetalinger eller feil "
                        "dato på et bilag."
                    ),
                    fallback_action=(
                        "Sammenlign kontoutskriften fra banken mot kontoen rundt denne datoen "
                        "og sjekk om inngående balanse eller innbetalinger mangler."
                    ),
                )
            )
            in_episode = False
            ep_start = None
            ep_lowest = ZERO
            ep_lowest_date = None
            ep_days = 0
            ep_vouchers = []

        if bal < ZERO:
            in_episode = True
            ep_start = chosen.fra
            ep_lowest = bal
            ep_lowest_date = chosen.fra
            ep_days = 1

        for day in dates:
            entries = day_map[day]
            day_delta = sum((deb - cred for _, _, deb, cred in entries), ZERO)
            bal += day_delta
            if bal < ZERO:
                if not in_episode:
                    in_episode = True
                    ep_start = day
                    ep_lowest = bal
                    ep_lowest_date = day
                    ep_days = 1
                    # Prefer credit lines on the bank account (outflows) that pushed it negative.
                    outflows = [(vid, pk) for pk, vid, _, cred in entries if cred > ZERO]
                    ep_vouchers = outflows or [(vid, pk) for pk, vid, _, _ in entries]
                else:
                    ep_days += 1
                    if bal < ep_lowest:
                        ep_lowest = bal
                        ep_lowest_date = day
                    if not ep_vouchers:
                        outflows = [(vid, pk) for pk, vid, _, cred in entries if cred > ZERO]
                        ep_vouchers = outflows or [(vid, pk) for pk, vid, _, _ in entries]
            else:
                if in_episode:
                    flush_episode(account)
        if in_episode:
            flush_episode(account)

    return findings


# --- Check 10: stor_endring -------------------------------------------------------------


async def _largest_vouchers_for_account(
    db: AsyncSession, company_id: int, chosen: Period, account_number: str
) -> list[tuple[str, int]]:
    rows = (
        await db.execute(
            select(
                Transaction.transaction_id,
                Transaction.id,
                TransactionLine.debit,
                TransactionLine.credit,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company_id,
                Account.company_id == company_id,
                Account.account_number == account_number,
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
                Transaction.posted_at.is_not(None),
                _still_stands(),
                Transaction.transaction_date >= chosen.fra,
                Transaction.transaction_date <= chosen.til,
            )
        )
    ).all()
    totals: dict[tuple[str, int], Decimal] = defaultdict(lambda: ZERO)
    for tx_id, tx_pk, debit, credit in rows:
        totals[(tx_id, tx_pk)] += (debit or ZERO) - (credit or ZERO)
    ranked = sorted(
        ((pair, amt) for pair, amt in totals.items() if amt > ZERO),
        key=lambda item: (-item[1], item[0][1]),
    )
    return [pair for pair, _ in ranked[:MAX_VOUCHERS_PER_FINDING]]


async def _largest_vouchers_for_hva(
    db: AsyncSession, company_id: int, chosen: Period, slug: str
) -> list[tuple[str, int]]:
    vocab_rows = await vocabulary.load(db, company_id)
    resolved = vocabulary.resolved(vocab_rows)
    matching_tag_ids = [
        tag_id
        for tag_id, target in resolved.items()
        if target.facet == Facet.HVA.value and target.slug == slug
    ]
    if not matching_tag_ids:
        return []
    rows = (
        await db.execute(
            select(
                Transaction.transaction_id,
                Transaction.id,
                TransactionLine.debit,
                TransactionLine.credit,
            )
            .select_from(KiLineTag)
            .join(TransactionLine, TransactionLine.id == KiLineTag.line_pk)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                KiLineTag.company_id == company_id,
                KiLineTag.tag_id.in_(matching_tag_ids),
                Journal.company_id == company_id,
                Account.company_id == company_id,
                Account.account_type == AccountType.KOSTNAD,
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
                Transaction.posted_at.is_not(None),
                _still_stands(),
                Transaction.transaction_date >= chosen.fra,
                Transaction.transaction_date <= chosen.til,
            )
        )
    ).all()
    totals: dict[tuple[str, int], Decimal] = defaultdict(lambda: ZERO)
    for tx_id, tx_pk, debit, credit in rows:
        totals[(tx_id, tx_pk)] += (debit or ZERO) - (credit or ZERO)
    ranked = sorted(
        ((pair, amt) for pair, amt in totals.items() if amt > ZERO),
        key=lambda item: (-item[1], item[0][1]),
    )
    return [pair for pair, _ in ranked[:MAX_VOUCHERS_PER_FINDING]]


async def check_stor_endring(
    db: AsyncSession, *, company: Company, chosen: Period
) -> list[CheckFinding]:
    """A cost ``hva`` (when coverage >= 90 %) or cost account up > 100 % and > 10 000 kr."""
    books = await figures.books(db, company=company)
    before = chosen.year_before()
    if not books.cover(before):
        return []

    use_hva = False
    now_parts: list[figures.Part] = []
    prev_parts: list[figures.Part] = []

    if company.ki_enabled:
        now_reading = await figures.per_hva(db, company=company, chosen=chosen, side=Side.KOSTNADER)
        prev_reading = await figures.per_hva(
            db, company=company, chosen=before, side=Side.KOSTNADER
        )
        if (
            now_reading.dekning is not None
            and now_reading.dekning >= figures.READ_ENOUGH
            and prev_reading.dekning is not None
            and prev_reading.dekning >= figures.READ_ENOUGH
        ):
            use_hva = True
            now_parts = now_reading.parts
            prev_parts = prev_reading.parts

    if not use_hva:
        now_parts = await figures.per_account(
            db, company=company, chosen=chosen, side=Side.KOSTNADER
        )
        prev_parts = await figures.per_account(
            db, company=company, chosen=before, side=Side.KOSTNADER
        )

    prev_map = {part.key: part.amount for part in prev_parts}
    findings: list[CheckFinding] = []
    for part in now_parts:
        if use_hva and part.key in NOT_A_COST:
            continue
        prev_amt = prev_map.get(part.key, ZERO)
        if prev_amt <= ZERO or part.amount <= ZERO:
            continue
        diff = part.amount - prev_amt
        if diff <= LARGE_CHANGE_KRONER:
            continue
        if diff / prev_amt <= LARGE_CHANGE_SHARE:
            continue
        pct = int(((diff / prev_amt) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        vouchers = (
            await _largest_vouchers_for_hva(db, company.id, chosen, part.key)
            if use_hva
            else await _largest_vouchers_for_account(db, company.id, chosen, part.key)
        )
        prefix = "hva" if use_hva else "konto"
        subject = f"{prefix}:{part.key}:{chosen.fra.year}"[:128]
        findings.append(
            CheckFinding(
                code="stor_endring",
                subject=subject,
                min_severity=Severity.TROLIG_OK,
                voucher_ids=tuple(v for v, _ in vouchers),
                transaction_pks=tuple(pk for _, pk in vouchers),
                facts={
                    "type": "kategori" if use_hva else "konto",
                    "navn": part.label,
                    "belop": _kr(part.amount),
                    "forrige": _kr(prev_amt),
                    "okning_kr": _kr(diff),
                    "okning_pst": pct,
                },
                fallback_title=f"{part.label} har økt med {pct} % (+{_kr_str(diff)})",
                fallback_explanation=(
                    f"{part.label} utgjør {_kr_str(part.amount)} i perioden mot "
                    f"{_kr_str(prev_amt)} i sammenligningsperioden, en økning på "
                    f"{_kr_str(diff)} ({pct} %)."
                ),
                fallback_action=(
                    "Sjekk de største bilagene bak økningen for å bekrefte at de er riktig "
                    "ført og tilhører denne perioden."
                ),
            )
        )
    return findings


# --- Run all checks ---------------------------------------------------------------------


async def run_all(db: AsyncSession, *, company: Company, chosen: Period) -> list[CheckFinding]:
    """Run every deterministic KI-revisor check for ``company`` over ``chosen``."""
    results: list[CheckFinding] = []
    for check_fn in (
        check_bilag_uten_dokument,
        check_mulig_dobbeltforing,
        check_kostnad_kan_vaere_driftsmiddel,
        check_representasjon_med_fradrag,
        check_utenlandsk_tjeneste_uten_omvendt_mva,
        check_hva_passer_ikke_konto,
        check_mulig_privat,
        check_kundefordring_forfalt,
        check_negativ_bank,
        check_stor_endring,
    ):
        results.extend(await check_fn(db, company=company, chosen=chosen))
    results.sort(
        key=lambda f: (-SEVERITY_RANK[f.min_severity], f.code, f.subject),
    )
    return results
