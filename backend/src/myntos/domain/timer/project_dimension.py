"""Automatic unification between ``time_project`` and SAF-T ``PROSJEKT`` dimensions.

Myntos keeps time tracking, mobile stopwatch/drive links, budgets, and fixed-price
milestones on :class:`~myntos.domain.timer.models.Project` while posted ledger
vouchers carry SAF-T analytical tags on
:class:`~myntos.domain.ledger.models.TransactionLineAnalysis`
referencing :class:`~myntos.domain.ledger.models.DimensionValue`.

Keeping the two synchronized automatically gives business owners one single
project list across ``/timer/``, ``/innkommende/``, ``/faktura/``,
``/kontantstrom/``, ``/bank/``, ``/leverandorfaktura/``, ``/reise/``,
``myntos-mobile``, and SAF-T 1.30 exports without ever setting up duplicate
dimensions by hand.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import driftsgrener
from myntos.domain.ledger.models import (
    Company,
    DimensionType,
    DimensionValue,
    TransactionLineAnalysis,
)
from myntos.domain.timer.errors import ProjectInactiveError, ProjectNotFoundError
from myntos.domain.timer.models import Project

_PROSJEKT_CODE = driftsgrener.PROSJEKT
_PROSJEKT_DESCRIPTION = "Prosjekt"
_MAX_PG_INT32 = 2_147_483_647


async def _ensure_project_dimension_type(db: AsyncSession, company: Company) -> DimensionType:
    """Return the company's ``PROSJEKT`` dimension type, creating it if absent."""
    existing = await dimension_service._dimensions(db, company)
    dim = dimension_service.find_kind(existing, _PROSJEKT_CODE)
    if dim is not None:
        if not dim.is_active:
            dim.is_active = True
            await db.flush()
        return dim
    try:
        return await dimension_service.create_dimension(
            db, company=company, code=_PROSJEKT_CODE, description=_PROSJEKT_DESCRIPTION
        )
    except dimension_service.DuplicateDimensionError:
        # Concurrent request created the PROSJEKT dimension first; re-read it.
        refreshed = await dimension_service._dimensions(db, company, populate_existing=True)
        dim = dimension_service.find_kind(refreshed, _PROSJEKT_CODE)
        if dim is None:
            raise
        if not dim.is_active:
            dim.is_active = True
            await db.flush()
        return dim


def _is_project_dimension_value(value: DimensionValue | None) -> bool:
    """True when ``value`` belongs to the company's ``PROSJEKT`` dimension."""
    if value is None or value.dimension_type is None:
        return False
    dim = value.dimension_type
    return dim.code == _PROSJEKT_CODE or driftsgrener.kind_of(dim.description) == _PROSJEKT_CODE


async def ensure_project_dimension_value(
    db: AsyncSession,
    *,
    company: Company,
    project: Project,
) -> DimensionValue:
    """Ensure ``project`` has a linked ``DimensionValue`` in ``company``'s ``PROSJEKT`` dimension.

    Preserves any explicit dimension link already stored on ``project`` (for
    example an ``AVDELING`` or ``DRIFTSGR`` value chosen manually). For projects
    without a link, reuses an unclaimed matching ``PROSJEKT`` value by code or
    creates a new one and stores ``project.dimension_value_id``.
    """
    if project.dimension_value_id is not None:
        return await dimension_service.get_value(
            db, company=company, value_pk=project.dimension_value_id
        )

    dim = await _ensure_project_dimension_type(db, company)
    code_value = project.code.strip()[: dimension_service.MAX_VALUE]
    desc_value = project.name.strip()[: dimension_service.MAX_DESCRIPTION]

    matched: DimensionValue | None = None
    for _attempt in range(5):
        claimed_ids = set(
            await db.scalars(
                select(Project.dimension_value_id).where(
                    Project.company_id == company.id,
                    Project.dimension_value_id.is_not(None),
                    Project.id != project.id,
                )
            )
        )

        existing_values = list(
            await db.scalars(
                select(DimensionValue)
                .where(DimensionValue.dimension_type_id == dim.id)
                .execution_options(populate_existing=True)
            )
        )
        matched = None
        for candidate in existing_values:
            if (
                candidate.value.casefold() == code_value.casefold()
                and candidate.id not in claimed_ids
            ):
                matched = candidate
                break

        if matched is not None:
            if project.active and not matched.is_active:
                matched.is_active = True
            if not matched.description.strip():
                matched.description = desc_value
            await db.flush()
            break

        # Guarantee a unique SAF-T AnalysisID within the dimension even if an
        # unrelated manually created value already took the raw code.
        taken_codes = {v.value.casefold() for v in existing_values}
        chosen_code = code_value
        if chosen_code.casefold() in taken_codes:
            suffix = 2
            while True:
                suffix_str = f"-{suffix}"
                candidate_code = (
                    f"{code_value[: dimension_service.MAX_VALUE - len(suffix_str)]}{suffix_str}"
                )
                if candidate_code.casefold() not in taken_codes:
                    chosen_code = candidate_code
                    break
                suffix += 1
        candidate_val = DimensionValue(
            dimension_type_id=dim.id,
            value=chosen_code,
            description=desc_value,
            is_active=project.active,
        )
        try:
            async with db.begin_nested():
                db.add(candidate_val)
                await db.flush()
            matched = candidate_val
            break
        except IntegrityError:
            # Concurrent caller either linked this project or claimed chosen_code;
            # check whether this project already has a link before retrying.
            current_dim_id = await db.scalar(
                select(Project.dimension_value_id).where(
                    Project.id == project.id,
                    Project.company_id == company.id,
                )
            )
            if current_dim_id is not None:
                project.dimension_value_id = int(current_dim_id)
                return await dimension_service.get_value(
                    db, company=company, value_pk=int(current_dim_id)
                )
            continue

    if matched is None:
        raise RuntimeError("could not allocate unique PROSJEKT dimension value")

    project.dimension_value_id = matched.id
    await db.flush()
    return await dimension_service.get_value(db, company=company, value_pk=matched.id)


async def sync_project_dimension_value(
    db: AsyncSession,
    *,
    company: Company,
    project: Project,
    name_changed: bool = False,
    active_changed: bool = False,
    code_changed: bool = False,
) -> None:
    """Keep an auto-linked ``PROSJEKT`` dimension value aligned with ``project`` updates.

    Never alters a non-``PROSJEKT`` dimension (e.g. a manually linked
    ``AVDELING``), and never mutates ``DimensionValue.value`` once posted GL
    lines reference it (SAF-T immutability).
    """
    if project.dimension_value_id is None:
        return
    value = await dimension_service.get_value(
        db, company=company, value_pk=project.dimension_value_id
    )
    if not _is_project_dimension_value(value):
        return

    if name_changed:
        value.description = project.name.strip()[: dimension_service.MAX_DESCRIPTION]
    if active_changed:
        value.is_active = project.active
        if project.active and not value.dimension_type.is_active:
            value.dimension_type.is_active = True
    if code_changed:
        used_lines = await db.scalar(
            select(func.count())
            .select_from(TransactionLineAnalysis)
            .where(TransactionLineAnalysis.dimension_value_id == value.id)
        )
        if not (used_lines or 0):
            new_code = project.code.strip()[: dimension_service.MAX_VALUE]
            siblings = list(
                await db.scalars(
                    select(DimensionValue).where(
                        DimensionValue.dimension_type_id == value.dimension_type_id
                    )
                )
            )
            if not any(
                other.id != value.id and other.value.casefold() == new_code.casefold()
                for other in siblings
            ):
                value.value = new_code
    await db.flush()


async def resolve_project_dimension_ids(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int | None,
    dimension_value_ids: Sequence[int] = (),
    require_active: bool = True,
) -> tuple[Project | None, list[int]]:
    """Validate optional ``project_id`` within ``company`` and merge its dimension value ID.

    Returns ``(project, merged_dimension_value_ids)``. Raises 404
    :class:`ProjectNotFoundError` for projects outside ``company`` and 409
    :class:`ProjectInactiveError` when ``require_active=True`` and the project is
    deactivated.
    """
    merged = list(dimension_value_ids)
    if project_id is None:
        return None, merged
    if project_id < 1 or project_id > _MAX_PG_INT32:
        raise ProjectNotFoundError("finner ikke prosjektet")

    project = await db.scalar(
        select(Project).where(Project.id == project_id, Project.company_id == company.id)
    )
    if project is None:
        raise ProjectNotFoundError("finner ikke prosjektet")
    if require_active and not project.active:
        raise ProjectInactiveError(
            f"prosjektet «{project.name}» er deaktivert. Aktiver det igjen før du kobler bilag "
            "eller fakturaer til det"
        )

    dim_value = await ensure_project_dimension_value(db, company=company, project=project)
    if dim_value.id not in merged:
        merged.append(dim_value.id)
    return project, merged


async def project_dimension_has_gl_lines(db: AsyncSession, *, dimension_value_id: int) -> bool:
    """True when posted GL lines reference ``dimension_value_id``."""
    count = await db.scalar(
        select(func.count())
        .select_from(TransactionLineAnalysis)
        .where(TransactionLineAnalysis.dimension_value_id == dimension_value_id)
    )
    return bool(count or 0)
