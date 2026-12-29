"""Control, quality, and HMS checklist operations (internkontrollforskriften § 5)."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.avtaler._validation import MAX_PG_INT32, reject_nul
from myntos.domain.avtaler.errors import (
    ControlChecklistItemNotFoundError,
    ControlChecklistNotFoundError,
    InvalidAvtalerDataError,
)
from myntos.domain.avtaler.models import (
    VALID_CHECKLIST_KINDS,
    VALID_CHECKLIST_RESULTS,
    VALID_CHECKLIST_STATUSES,
    ChecklistItemResult,
    ChecklistKind,
    ChecklistStatus,
    ControlChecklist,
    ControlChecklistItem,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.statutory import today_in_norway
from myntos.domain.timer.models import Project

HMS_STARTER_PROMPTS: tuple[str, ...] = (
    "Rømningsveier er frie, merket og belyst; brannslukkingsutstyr er kontrollert.",
    "Førstehjelpsutstyr er komplett, tilgjengelig og ikke utgått på dato.",
    "Verneutstyr og ergonomisk arbeidsplassutstyr er tilgjengelig og i bruk.",
    "Stoffkartotek og sikkerhetsdatablad for eventuelle kjemikalier er oppdatert.",
    "Elektriske anlegg, kabler og maskiner er visuelt kontrollert uten synlige feil.",
    "Avvikssystemet er gjennomgått og tidligere meldte HMS-avvik er fulgt opp.",
    "Nødvendig HMS-opplæring, kurs og sertifikater for ansatte er gyldige.",
    "Arbeidsmiljø, inneklima, orden og renhold på arbeidsplassen er vurdert.",
)


async def _verify_project(db: AsyncSession, company: Company, project_id: int | None) -> None:
    if project_id is None:
        return
    if project_id < 1 or project_id > MAX_PG_INT32:
        raise InvalidAvtalerDataError("Finner ikke oppgitt prosjekt i dette selskapet")
    exists = await db.scalar(
        select(Project.id).where(Project.id == project_id, Project.company_id == company.id)
    )
    if exists is None:
        raise InvalidAvtalerDataError("Finner ikke oppgitt prosjekt i dette selskapet")


async def list_checklists(
    db: AsyncSession,
    *,
    company: Company,
    checklist_kind: str | None = None,
    project_id: int | None = None,
) -> list[ControlChecklist]:
    if project_id is not None and (project_id < 1 or project_id > MAX_PG_INT32):
        return []
    query = (
        select(ControlChecklist)
        .options(selectinload(ControlChecklist.items))
        .where(ControlChecklist.company_id == company.id)
    )
    if checklist_kind:
        cleaned_kind = checklist_kind.replace("\x00", "").strip().lower()
        if cleaned_kind:
            query = query.where(ControlChecklist.checklist_kind == cleaned_kind)
    if project_id is not None:
        query = query.where(ControlChecklist.project_id == project_id)
    query = query.order_by(ControlChecklist.created_at.desc(), ControlChecklist.id.desc())
    return list(await db.scalars(query))


async def get_checklist(
    db: AsyncSession, *, company: Company, checklist_id: int, for_update: bool = False
) -> ControlChecklist:
    if checklist_id < 1 or checklist_id > MAX_PG_INT32:
        raise ControlChecklistNotFoundError("finner ikke kontrollskjemaet")
    stmt = (
        select(ControlChecklist)
        .options(selectinload(ControlChecklist.items))
        .where(
            ControlChecklist.id == checklist_id,
            ControlChecklist.company_id == company.id,
        )
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = await db.scalar(stmt)
    if row is None:
        raise ControlChecklistNotFoundError("finner ikke kontrollskjemaet")
    return row


async def create_checklist(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    title: str,
    checklist_kind: str = ChecklistKind.HMS.value,
    project_id: int | None = None,
    prompts: Sequence[str] = (),
) -> ControlChecklist:
    reject_nul(title, checklist_kind, *prompts)
    cleaned_title = title.strip()
    if not cleaned_title:
        raise InvalidAvtalerDataError("Tittel på kontrollskjemaet må fylles ut")
    kind = checklist_kind.strip().lower()
    if kind not in VALID_CHECKLIST_KINDS:
        raise InvalidAvtalerDataError(f"Ukjent skjematype: {checklist_kind!r}")
    await _verify_project(db, company, project_id)

    checklist = ControlChecklist(
        company_id=company.id,
        checklist_kind=kind,
        title=cleaned_title,
        project_id=project_id,
        status=ChecklistStatus.APEN.value,
        created_by_user_id=user_id,
    )
    db.add(checklist)
    await db.flush()

    for idx, raw_prompt in enumerate(prompts, start=1):
        prompt = raw_prompt.strip()
        if not prompt:
            continue
        item = ControlChecklistItem(
            company_id=company.id,
            checklist_id=checklist.id,
            prompt=prompt[:300],
            result=ChecklistItemResult.VENTER.value,
            sort_order=idx,
        )
        db.add(item)
    await db.flush()
    return await get_checklist(db, company=company, checklist_id=checklist.id)


async def create_hms_starter_checklist(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    title: str | None = None,
    project_id: int | None = None,
) -> ControlChecklist:
    """Create a Norwegian statutory HMS vernerunde / internkontroll starter checklist."""
    today = today_in_norway()
    resolved_title = (
        title.strip()
        if title and title.strip()
        else f"HMS vernerunde og internkontroll ({today.strftime('%d.%m.%Y')})"
    )
    return await create_checklist(
        db,
        company=company,
        user_id=user_id,
        title=resolved_title,
        checklist_kind=ChecklistKind.HMS.value,
        project_id=project_id,
        prompts=HMS_STARTER_PROMPTS,
    )


async def update_checklist_item(
    db: AsyncSession,
    *,
    company: Company,
    checklist_id: int,
    item_id: int,
    result: str,
    comment: str | None = None,
) -> ControlChecklistItem:
    reject_nul(result, comment)
    checklist = await get_checklist(db, company=company, checklist_id=checklist_id, for_update=True)
    if checklist.signed_at is not None:
        raise InvalidAvtalerDataError("Kontrollskjemaet er allerede signert og kan ikke endres")
    cleaned_result = result.strip().lower()
    if cleaned_result not in VALID_CHECKLIST_RESULTS:
        raise InvalidAvtalerDataError(f"Ukjent kontrollresultat: {result!r}")
    if item_id < 1 or item_id > MAX_PG_INT32:
        raise ControlChecklistItemNotFoundError("finner ikke kontrollpunktet")
    item = await db.scalar(
        select(ControlChecklistItem)
        .where(
            ControlChecklistItem.id == item_id,
            ControlChecklistItem.checklist_id == checklist_id,
            ControlChecklistItem.company_id == company.id,
        )
        .execution_options(populate_existing=True)
    )
    if item is None:
        raise ControlChecklistItemNotFoundError("finner ikke kontrollpunktet")
    item.result = cleaned_result
    if comment is not None:
        item.comment = comment.strip() or None
    await db.flush()
    return item


async def sign_checklist(
    db: AsyncSession,
    *,
    company: Company,
    checklist_id: int,
    signed_by_name: str,
    status: str = ChecklistStatus.GODKJENT.value,
) -> ControlChecklist:
    reject_nul(signed_by_name, status)
    checklist = await get_checklist(db, company=company, checklist_id=checklist_id, for_update=True)
    if checklist.signed_at is not None:
        raise InvalidAvtalerDataError("Kontrollskjemaet er allerede signert")
    signer = signed_by_name.strip()
    if not signer:
        raise InvalidAvtalerDataError("Navn på den som signerer må fylles ut")
    st = status.strip().lower()
    if st not in VALID_CHECKLIST_STATUSES or st == ChecklistStatus.APEN.value:
        raise InvalidAvtalerDataError(
            "Signering må sette status til 'godkjent' eller 'avvik_lukket'"
        )
    pending = [i for i in checklist.items if i.result == ChecklistItemResult.VENTER.value]
    if pending:
        raise InvalidAvtalerDataError(
            f"Kan ikke signere kontrollskjemaet: {len(pending)} punkt(er) står som 'venter'."
        )
    checklist.status = st
    checklist.signed_by_name = signer
    checklist.signed_at = utc_now()
    await db.flush()
    return checklist


async def delete_checklist(db: AsyncSession, *, company: Company, checklist_id: int) -> None:
    checklist = await get_checklist(db, company=company, checklist_id=checklist_id, for_update=True)
    await db.delete(checklist)
    await db.flush()
