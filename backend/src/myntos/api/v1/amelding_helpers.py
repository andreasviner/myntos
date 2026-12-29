"""Shared input parsers and response serializers for A-melding API routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import Path

from myntos.amelding import service
from myntos.amelding._post_io import MAX_PG_INT32, AmeldingPostIoCaller
from myntos.amelding.a07_import import A07ImportResult
from myntos.amelding.errors import InvalidAmeldingDataError
from myntos.amelding.models import AmeldingReconciliation, AmeldingSubmission
from myntos.amelding.reconcile import ReconciliationResult
from myntos.api.deps import CurrentCompany
from myntos.core.error_messages_en import localize_list, localize_text
from myntos.domain.identity.access import Permission

from .amelding_schemas import (
    A07ImportEmploymentResponse,
    A07ImportRecipientResponse,
    A07ImportResponse,
    AmeldingSubmissionResponse,
    ReconciliationResponse,
)
from .lonn_helpers import _MONTH_ERROR, _YEAR_ERROR, _parse_int_in_range

_FILED_ON_DATE_ERROR = "oppgi en gyldig innsendingsdato (ÅÅÅÅ-MM-DD)"
PgIdPath = Annotated[int, Path(ge=1, le=MAX_PG_INT32)]


def _capture_post_io_caller(
    context: CurrentCompany,
    *,
    permission: Permission = Permission.LEDGER_WRITE,
    human_only: bool = False,
) -> AmeldingPostIoCaller:
    """Snapshot caller identity before external I/O so post-I/O checks never lazy-load."""
    return AmeldingPostIoCaller(
        membership_id=context.membership.id,
        user_id=context.membership.user_id,
        session_id=context.session.id if context.session is not None else None,
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
        is_integration_key=bool(context.agent_key is not None and context.agent_key.is_integration),
        required_permission=permission,
        human_only=human_only,
    )


def _parse_year(raw: int | str) -> int:
    return _parse_int_in_range(
        raw,
        min_value=2020,
        max_value=2100,
        error_message=_YEAR_ERROR,
        error_cls=InvalidAmeldingDataError,
    )


def _parse_month(raw: int | str) -> int:
    return _parse_int_in_range(
        raw,
        min_value=1,
        max_value=12,
        error_message=_MONTH_ERROR,
        error_cls=InvalidAmeldingDataError,
    )


def _submission_response(row: AmeldingSubmission) -> AmeldingSubmissionResponse:
    return AmeldingSubmissionResponse(
        id=row.id,
        year=row.year,
        month=row.month,
        period=row.period,
        status=row.status,
        idempotency_key=row.idempotency_key,
        forsendelses_id=row.forsendelses_id,
        dialog_id=row.dialog_id,
        is_replacement=row.is_replacement,
        opplysningspliktig_orgnr=row.opplysningspliktig_orgnr,
        virksomhet_orgnr=row.virksomhet_orgnr,
        total_gross=row.total_gross,
        total_forskuddstrekk=row.total_forskuddstrekk,
        total_aga=row.total_aga,
        total_aga_basis=row.total_aga_basis,
        employee_count=row.employee_count,
        a03_status_code=row.a03_status_code,
        a03_messages=row.a03_messages,
        betaling_kontonummer=row.betaling_kontonummer,
        forskuddstrekk_kid=row.forskuddstrekk_kid,
        forskuddstrekk_forfall=row.forskuddstrekk_forfall,
        aga_kid=row.aga_kid,
        aga_forfall=row.aga_forfall,
        error_message=localize_text(row.error_message) if row.error_message else None,
        filed_elsewhere_on=row.filed_elsewhere_on,
        filed_elsewhere_source=row.filed_elsewhere_source,
        filed_elsewhere_note=row.filed_elsewhere_note,
        withdrawn_at=row.withdrawn_at,
        created_at=row.created_at,
        submitted_at=row.submitted_at,
        confirmed_at=row.confirmed_at,
    )


def _reconciliation_response(
    result: ReconciliationResult,
    row: AmeldingReconciliation | None,
    *,
    synced_external_count: int = 0,
) -> ReconciliationResponse:
    return ReconciliationResponse(
        year=result.year,
        month_from=result.month_from,
        month_to=result.month_to,
        source=result.source,
        a07_reference=result.a07_reference,
        fetched_at=row.created_at if row is not None else None,
        reported_gross=result.reported_gross,
        reported_forskuddstrekk=result.reported_forskuddstrekk,
        reported_aga=result.reported_aga,
        reported_aga_basis=result.reported_aga_basis,
        ledger_5000=result.ledger_5000,
        ledger_2600=result.ledger_2600,
        ledger_2770=result.ledger_2770,
        diff_gross=result.diff_gross,
        diff_forskuddstrekk=result.diff_forskuddstrekk,
        diff_aga=result.diff_aga,
        is_balanced=result.is_balanced,
        discrepancies=localize_list(result.discrepancies),
        confirmed_months=service.extract_confirmed_months(row.details if row is not None else None),
        synced_external_count=synced_external_count,
    )


def _a07_import_response(result: A07ImportResult) -> A07ImportResponse:
    return A07ImportResponse(
        company_id=result.company_id,
        source=result.source,
        dry_run=result.dry_run,
        a07_reference=result.a07_reference,
        opplysningspliktig_orgnr=result.opplysningspliktig_orgnr,
        virksomhet_orgnr=result.virksomhet_orgnr,
        aga_zone=result.aga_zone,
        year=result.year,
        month_from=result.month_from,
        month_to=result.month_to,
        will_update_settings=result.will_update_settings,
        settings_updated=result.settings_updated,
        employees_created=result.employees_created,
        employees_existing=result.employees_existing,
        employments_created=result.employments_created,
        employments_existing=result.employments_existing,
        invalid_recipients_skipped=result.invalid_recipients_skipped,
        sum_gross=result.sum_gross,
        sum_forskuddstrekk=result.sum_forskuddstrekk,
        sum_aga=result.sum_aga,
        sum_aga_basis=result.sum_aga_basis,
        existing_salary_in_ledger=result.existing_salary_in_ledger,
        ledger_already_has_salary=result.ledger_already_has_salary,
        ytd_payroll_imported=result.ytd_payroll_imported,
        payroll_run_id=result.payroll_run_id,
        voucher_number=result.voucher_number,
        reconciliation_id=result.reconciliation_id,
        warnings=localize_list(result.warnings),
        recipients=[
            A07ImportRecipientResponse(
                fnr_masked=rec.fnr_masked,
                full_name=rec.full_name,
                action=rec.action,
                employee_id=rec.employee_id,
                employments=[
                    A07ImportEmploymentResponse(
                        arbeidsforhold_id=af.arbeidsforhold_id,
                        employment_type=af.employment_type,
                        start_date=af.start_date,
                        end_date=af.end_date,
                        occupation_code=af.occupation_code,
                        fte_percent=af.fte_percent,
                        hours_per_week=af.hours_per_week,
                        action=af.action,
                    )
                    for af in rec.employments
                ],
                new_employments_count=rec.new_employments_count,
                gross_total=rec.gross_total,
                feriepenger_basis=rec.feriepenger_basis,
                forskuddstrekk=rec.forskuddstrekk,
                otp_amount=rec.otp_amount,
            )
            for rec in result.recipients
        ],
    )
