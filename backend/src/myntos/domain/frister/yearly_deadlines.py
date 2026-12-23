"""Yearly statutory deadline evaluation (skattemelding, aksjonærregister, årsregnskap)."""

from __future__ import annotations

from datetime import date

from myntos.domain.frister import rules
from myntos.domain.frister.rules import Kind, YearlyDeadline
from myntos.domain.frister.types import WINDOW, DoneBy, Frist, _shown
from myntos.domain.ledger.models import Company, CompanyRegisterSnapshot


def _register_year(value: object) -> int | None:
    """The year at the front of a register date or year string, or nothing."""
    if not isinstance(value, str) or len(value) < 4 or not value[:4].isdigit():
        return None
    return int(value[:4])


def _yearly_from_loaded(
    company: Company,
    today: date,
    snapshot: CompanyRegisterSnapshot | None,
    filed_skattemelding: set[int],
    filed_aksjonaer: set[int],
    filed_aarsregnskap: set[int],
) -> list[Frist]:
    if not rules.covers_yearly(company.organisation_form):
        return []
    unit = snapshot.unit if snapshot is not None and isinstance(snapshot.unit, dict) else {}
    # No duty for a year the company did not exist in. Stiftelsesdato first:
    # an AS exists from its founding, and is registered some days later.
    founded = _register_year(unit.get("established_on")) or _register_year(
        unit.get("registered_on")
    )
    years = range((today - WINDOW).year - 1, (today + WINDOW).year + 1)
    last_accounts = _register_year(unit.get("last_submitted_annual_accounts"))
    asked_on = snapshot.fetched_at.date() if snapshot is not None else None

    found: list[Frist] = []
    for year in years:
        if founded is not None and year < founded:
            continue
        # The last year of a wound-up company has no calendar date: its
        # skattemelding goes before the company is deleted
        # (docs/integrations/skatteetaten.md, «A dissolved company's last
        # year»), and the page says so instead of naming a day it is not.
        if company.wound_up_on is not None and year >= company.wound_up_on.year:
            continue
        for duty in rules.yearly(company.organisation_form, year):
            done, done_by = _yearly_done(
                duty,
                filed_skattemelding,
                filed_aksjonaer,
                filed_aarsregnskap,
                last_accounts,
                asked_on,
            )
            frist = Frist(
                kind=duty.kind,
                deadline=duty.deadline,
                label=duty.label,
                year=duty.year,
                recipient=duty.recipient,
                files_from_myntos=duty.files_from_myntos,
                done=done,
                done_by=done_by,
                note=duty.note,
                opprinnelig_frist=duty.opprinnelig_frist,
                flyttet_grunn=duty.flyttet_grunn,
            )
            if _shown(frist, today):
                found.append(frist)
    return found


def _yearly_done(
    duty: YearlyDeadline,
    filed_skattemelding: set[int],
    filed_aksjonaer: set[int],
    filed_aarsregnskap: set[int],
    last_accounts: int | None,
    asked_on: date | None,
) -> tuple[bool | None, str | None]:
    if duty.kind is Kind.SKATTEMELDING and duty.files_from_myntos:
        # Filed from Myntos is known. Not filed from Myntos is not «not filed»:
        # the first year in Myntos usually went from the old program.
        return (True, DoneBy.MYNTOS) if duty.year in filed_skattemelding else (None, None)
    if duty.kind is Kind.AKSJONAERREGISTEROPPGAVE and duty.files_from_myntos:
        return (True, DoneBy.MYNTOS) if duty.year in filed_aksjonaer else (None, None)
    if duty.kind is Kind.ARSREGNSKAP:
        if duty.files_from_myntos and duty.year in filed_aarsregnskap:
            return True, DoneBy.MYNTOS
        if last_accounts is not None:
            if last_accounts >= duty.year:
                return True, DoneBy.REGNSKAPSREGISTERET
            # Missing only when the register was asked after the deadline. Asked
            # before it, «not yet received» is what every company's answer says.
            if asked_on is not None and asked_on > duty.deadline:
                return False, None
    return None, None
