"""Account mapping, IMPORT journal lookup, and SAF-T dimension extraction."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.arsoppgjor import opening
from myntos.domain.arsoppgjor.findings import Finding, feil, merknad
from myntos.domain.ledger import dimensions, driftsgrener, landbruk
from myntos.domain.ledger.chart import (
    IMPORT_JOURNAL_DESCRIPTION,
    IMPORT_JOURNAL_ID,
    IMPORT_JOURNAL_TYPE,
)
from myntos.domain.ledger.models import Company, DimensionType, Journal
from myntos.saft.opening_import import folds_into_vat_settlement, target_account
from myntos.saft.reader import AnalysisRecord, SourceAccount, SourceLine
from myntos.saft.voucher_import.types import _FARM_ACCOUNT, _PARENTHETICAL, DimensionToAdd


def account_map(
    standing: opening.OpeningVoucher | None, accounts: Sequence[SourceAccount]
) -> dict[str, str]:
    """The file's account ids that the standing opening balance put somewhere else.

    The opening balance's lines from a SAF-T file start with the file's account
    id (:mod:`myntos.saft.opening_import`), so a row the person moved, the
    driftskreditt to 1920, says so in its text. The VAT accounts moved to 2740
    are not followed: that is last year's VAT being settled, and this year's
    goes on 2700 and 2710 as before.
    """
    if standing is None:
        return {}
    by_id = {account.account_id: account for account in accounts}
    moved: dict[str, str] = {}
    for line in standing.lines:
        if line.party_pk is not None:
            continue
        token = (line.description or "").split(" ", 1)[0]
        source = by_id.get(token)
        if source is None:
            continue
        default = target_account(token)
        if line.account_number == default or folds_into_vat_settlement(default, source):
            continue
        moved[token] = line.account_number
    return moved


async def _journal(db: AsyncSession, company: Company, *, create: bool) -> Journal | None:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == IMPORT_JOURNAL_ID
        )
    )
    if journal is None and create:
        journal = Journal(
            company_id=company.id,
            journal_id=IMPORT_JOURNAL_ID,
            description=IMPORT_JOURNAL_DESCRIPTION,
            journal_type=IMPORT_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()
    return journal


async def _company_dimensions(db: AsyncSession, company: Company) -> list[DimensionType]:
    return list(
        await db.scalars(
            select(DimensionType)
            .where(DimensionType.company_id == company.id)
            .options(selectinload(DimensionType.values))
            .order_by(DimensionType.code)
        )
    )


def _product_name(description: str, code: str) -> str:
    """«Hvete» from «Lagerbeh.: Korn (Hvete)»; the whole description when it has no brackets."""
    found = _PARENTHETICAL.search(description)
    name = found.group(1) if found else description
    return name.strip()[: dimensions.MAX_DESCRIPTION] or f"Produkt {code}"


class _Dimensions:
    """Which avdeling, prosjekt or driftsgren each line of the file belongs to.

    Gathers, while the lines are read, what the review says about them: the
    values the company lacks, the file's dimensions left behind, and the lines
    where the account and the line disagree.
    """

    def __init__(
        self,
        company: Company,
        balances_analysis: Sequence[AnalysisRecord],
        accounts: dict[str, SourceAccount],
        existing: Sequence[DimensionType],
    ) -> None:
        self.farm = landbruk.is_enabled(company)
        self.accounts = accounts
        self.existing = existing
        self.type_names: dict[str, str] = {}
        self.type_kinds: dict[str, str] = {}
        self.names: dict[tuple[str, str], str] = {}
        for record in balances_analysis:
            self.type_names.setdefault(record.analysis_type, record.type_description)
            kind = driftsgrener.kind_of(record.type_description)
            if kind is None:
                continue
            self.type_kinds[record.analysis_type] = kind
            self.names.setdefault((kind, record.analysis_id), record.description)
        self.used: dict[tuple[str, str], None] = {}
        self.dropped: set[str] = set()
        self.from_account = 0
        self.disagree = 0
        self.split = 0

    def of(self, line: SourceLine) -> tuple[tuple[str, str], ...]:
        chosen: dict[str, str] = {}
        for item in line.analysis:
            kind = self.type_kinds.get(item.analysis_type)
            if kind is None:
                self.dropped.add(self.type_names.get(item.analysis_type, item.analysis_type))
                continue
            if kind in chosen:
                # SAF-T lets a file split a line between two values of one
                # dimension; Myntos puts a line on one. The first stands.
                if chosen[kind] != item.analysis_id:
                    self.split += 1
                continue
            chosen[kind] = item.analysis_id
        matched = _FARM_ACCOUNT.match(line.account_id) if self.farm else None
        if matched is not None and matched.group(1) in driftsgrener.DEPARTMENT_NAMES:
            department, product = matched.group(1), matched.group(2)
            self.from_account += 1
            own = chosen.get(driftsgrener.AVDELING)
            if own is None:
                chosen[driftsgrener.AVDELING] = department
                self.names.setdefault(
                    (driftsgrener.AVDELING, department),
                    driftsgrener.DEPARTMENT_NAMES[department],
                )
            elif own != department:
                self.disagree += 1
            if product is not None and driftsgrener.PRODUKT not in chosen:
                chosen[driftsgrener.PRODUKT] = product
                account = self.accounts.get(line.account_id)
                self.names.setdefault(
                    (driftsgrener.PRODUKT, product),
                    _product_name(account.description if account else "", product),
                )
        for key in chosen.items():
            self.used.setdefault(key)
        return tuple(sorted(chosen.items()))

    def to_add(self) -> list[DimensionToAdd]:
        found: list[DimensionToAdd] = []
        for kind, value in self.used:
            dimension = dimensions.find_kind(self.existing, kind)
            if dimension is not None and any(item.value == value for item in dimension.values):
                continue
            found.append(
                DimensionToAdd(
                    code=dimension.code if dimension is not None else kind,
                    dimension_description=(
                        dimension.description
                        if dimension is not None
                        else driftsgrener.KIND_NAMES[kind]
                    ),
                    dimension_id=dimension.id if dimension is not None else None,
                    value=value,
                    description=(self.names.get((kind, value)) or value)[
                        : dimensions.MAX_DESCRIPTION
                    ],
                )
            )
        return sorted(found, key=lambda item: (item.code, item.value.zfill(12)))

    def findings(self) -> list[Finding]:
        found: list[Finding] = []
        missing = self.to_add()
        if missing:
            kinds = sorted({item.dimension_description for item in missing})
            found.append(
                feil(
                    "dimensjoner_mangler",
                    f"Bilagene fører på {len(missing)} verdier for "
                    + ", ".join(kinds)
                    + " som ikke finnes i Myntos ennå. Legg dem til, så får linjene dem: en "
                    "linje som er ført, kan ikke få en avdeling etterpå.",
                )
            )
        if self.dropped:
            found.append(
                merknad(
                    "dimensjoner_utelatt",
                    "Filen sorterer også linjene etter "
                    + ", ".join(f"«{name}»" for name in sorted(self.dropped))
                    + ". Myntos tar med avdelinger, prosjekter, driftsgrener og produkter, og "
                    "lar resten bli i det gamle programmet.",
                )
            )
        if self.from_account:
            found.append(
                merknad(
                    "avdeling_fra_kontonummer",
                    "Kontonumrene i filen har avdelingen etter de fire sifrene, og noen også et "
                    "produkt (145120512 er konto 1451, avdeling 20, produkt 512). Linjene får dem "
                    "som «Avdeling» og «Produkt».",
                )
            )
        if self.disagree:
            found.append(
                merknad(
                    "avdeling_ulik_kontonummer",
                    f"På {self.disagree} linjer sier linjen selv en annen avdeling enn "
                    "kontonummeret. Linjens egen avdeling er brukt, som i det gamle programmet.",
                )
            )
        if self.split:
            found.append(
                merknad(
                    "dimensjon_delt",
                    f"{self.split} linjer er delt mellom to verdier i samme dimensjon. Myntos "
                    "fører en linje på én verdi, og den første i filen er brukt.",
                )
            )
        return found
