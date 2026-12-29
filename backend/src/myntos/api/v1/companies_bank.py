"""Company bank account CRUD endpoints mounted onto the companies router.

Every endpoint returns the full :class:`CompanyResponse` rather than just the
changed account so the frontend keeps a single authoritative company snapshot
(see ``docs/company-isolation.md``), and promoting one account updates the
previous primary account in the same transaction.
"""

from __future__ import annotations

from fastapi import APIRouter, status
from pydantic import BaseModel, Field, field_validator

from myntos.api.deps import CurrentCompany, DbSession
from myntos.api.v1.companies_register import lock_company_for_manager
from myntos.api.v1.companies_schemas import CompanyResponse
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.service.common import _is_control_or_line_break
from myntos.domain.ledger import service as ledger_service

router = APIRouter(tags=["companies"])


def _reject_label_control_chars(value: object) -> object:
    if isinstance(value, str) and any(_is_control_or_line_break(ch) for ch in value):
        raise ValueError("feltet kan ikke inneholde linjeskift eller kontrolltegn")
    return value


class CreateBankAccountRequest(BaseModel):
    # For ``norsk_bank``: eleven digits (separators and Norwegian IBAN prefix
    # accepted and stripped; mod-11 check digit verified in the domain).
    # For ``aksjemegler`` / ``annet``: optional depot/account reference (up to
    # 64 chars; when omitted, a descriptive ``label`` is required and the auto-
    # allocated ``1960``-series GL number is used as reference).
    # For ``utenlandsk_bank``: IBAN or foreign account number.
    account: str = Field(default="", max_length=64)
    account_kind: str = Field(default="norsk_bank", max_length=24)
    label: str | None = Field(default=None, max_length=64)
    # Optional ISO 13616 IBAN and ISO 9362 BIC/SWIFT for international and
    # foreign-currency invoices (validated in domain/ledger/bankkonto.py).
    iban: str | None = Field(default=None, max_length=42)
    bic: str | None = Field(default=None, max_length=16)
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    # Optional NS 4102 GL account number (e.g. "1960", "1961", "1921"). When
    # omitted on ``aksjemegler``, ``utenlandsk_bank``, or ``annet``, Myntos
    # automatically allocates and creates the next free sub-account under 1960
    # (1960, 1961, 1962, ...) marked ``is_bank_account=True``.
    ledger_account_number: str | None = Field(default=None, max_length=32)
    # Omitted means "not the default", except on the first Norwegian account,
    # where the domain makes it primary regardless: a company with Norwegian
    # accounts and no default has nowhere for invoices to be paid.
    is_primary: bool = False
    # Set true only when this bank account has an active Nets OCR/KID agreement
    # with the bank; without one, Norwegian banks reject KID payments.
    ocr_enabled: bool = False
    ocr_kid_format: str = Field(default="unik", max_length=24)
    ocr_kid_length: int | None = None
    ocr_kid_modulus: str = Field(default="mod10", max_length=8)

    @field_validator("label", mode="before")
    @classmethod
    def _validate_label(cls, value: object) -> object:
        return _reject_label_control_chars(value)


class UpdateBankAccountRequest(BaseModel):
    """Every field omitted is left alone.

    An empty ``label``, ``iban``, or ``bic`` clears the field. An empty
    ``account`` is refused, because an account row with no number is not a thing
    that can exist: deleting it is. Setting ``ocr_kid_length`` explicitly to
    ``null`` switches back to variable KID length.
    """

    account: str | None = Field(default=None, max_length=64)
    account_kind: str | None = Field(default=None, max_length=24)
    label: str | None = Field(default=None, max_length=64)
    iban: str | None = Field(default=None, max_length=42)
    bic: str | None = Field(default=None, max_length=16)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    ledger_account_number: str | None = Field(default=None, max_length=32)
    # ``true`` promotes this account and demotes whichever held it. ``false`` is
    # accepted on any other account, so a form that resubmits every field it
    # shows goes on working, and refused on the primary itself with
    # ``primary_bank_account_required``.
    is_primary: bool | None = None
    ocr_enabled: bool | None = None
    ocr_kid_format: str | None = Field(default=None, max_length=24)
    ocr_kid_length: int | None = None
    ocr_kid_modulus: str | None = Field(default=None, max_length=8)

    @field_validator("label", mode="before")
    @classmethod
    def _validate_label(cls, value: object) -> object:
        return _reject_label_control_chars(value)


@router.post("/companies/{company_id}/bankkontoer", status_code=status.HTTP_201_CREATED)
async def add_bank_account(
    payload: CreateBankAccountRequest, context: CurrentCompany, db: DbSession
) -> CompanyResponse:
    """Add a bank, brokerage (1960), foreign bank (1960), or other deposit account.

    ``ORGANIZATION_MANAGE`` and not ``LEDGER_WRITE``, for the same reason as the
    company's own details: this is not a bookkeeping entry, it defines the
    company's bank and brokerage accounts (and where invoices may be paid).

    For ``account_kind`` in ``aksjemegler`` (e.g. Nordnet), ``utenlandsk_bank``,
    or ``annet``, Myntos automatically creates and links the next free NS 4102
    ``1960`` sub-account (``1960``, ``1961``, ``1962``, ...) marked
    ``is_bank_account=True`` unless an explicit ``ledger_account_number`` is
    supplied.

    Two refusals worth telling apart: 422 ``invalid_bank_account`` for a number,
    IBAN, BIC, account kind, currency, or OCR KID setting that fails validation,
    and 409 ``duplicate_bank_account`` for an account reference the company
    already holds.
    """
    from myntos.api.v1.companies import _company_response_with_counts

    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    fresh_company, fresh_membership = await lock_company_for_manager(
        db,
        company_id=context.company.id,
        membership_id=context.membership.id,
        user_id=context.membership.user_id,
        session_id=context.session.id if context.session is not None else None,
    )
    await ledger_service.add_bank_account(
        db,
        company=fresh_company,
        account=payload.account,
        account_kind=payload.account_kind,
        label=payload.label,
        iban=payload.iban,
        bic=payload.bic,
        currency=payload.currency,
        ledger_account_number=payload.ledger_account_number,
        is_primary=payload.is_primary,
        ocr_enabled=payload.ocr_enabled,
        ocr_kid_format=payload.ocr_kid_format,
        ocr_kid_length=(
            payload.ocr_kid_length
            if "ocr_kid_length" in payload.model_fields_set
            else ledger_service.UNSET
        ),
        ocr_kid_modulus=payload.ocr_kid_modulus,
    )
    return await _company_response_with_counts(db, fresh_company, fresh_membership)


@router.patch("/companies/{company_id}/bankkontoer/{bank_account_id}")
async def update_bank_account(
    payload: UpdateBankAccountRequest,
    bank_account_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> CompanyResponse:
    """Update a bank account's number, label, IBAN/BIC, currency, GL account, OCR, or primary flag.

    An account belonging to another company is a 404 and not a 403, like every
    other sub-resource here: these ids are sequential, and confirming which of
    them exist would turn the API into a way to count somebody else's accounts.
    """
    from myntos.api.v1.companies import _company_response_with_counts

    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    fresh_company, fresh_membership = await lock_company_for_manager(
        db,
        company_id=context.company.id,
        membership_id=context.membership.id,
        user_id=context.membership.user_id,
        session_id=context.session.id if context.session is not None else None,
    )
    fields = payload.model_fields_set
    await ledger_service.update_bank_account(
        db,
        company=fresh_company,
        bank_account_pk=bank_account_id,
        account=payload.account,
        account_kind=payload.account_kind,
        label=payload.label,
        iban=payload.iban,
        bic=payload.bic,
        currency=payload.currency,
        ledger_account_number=(
            payload.ledger_account_number
            if "ledger_account_number" in fields
            else ledger_service.UNSET
        ),
        is_primary=payload.is_primary,
        ocr_enabled=payload.ocr_enabled,
        ocr_kid_format=payload.ocr_kid_format,
        ocr_kid_length=(
            payload.ocr_kid_length if "ocr_kid_length" in fields else ledger_service.UNSET
        ),
        ocr_kid_modulus=payload.ocr_kid_modulus,
    )
    return await _company_response_with_counts(db, fresh_company, fresh_membership)


@router.delete("/companies/{company_id}/bankkontoer/{bank_account_id}")
async def delete_bank_account(
    bank_account_id: int, context: CurrentCompany, db: DbSession
) -> CompanyResponse:
    """Close an account. Issued documents keep the number they were issued with.

    Nothing is refused: a salgsdokument carries its own snapshot, and a draft
    pointed at this account falls back to the primary the next time it is saved.
    Deleting the primary promotes the oldest account that remains, so the
    company never ends up with several accounts and no default.
    """
    from myntos.api.v1.companies import _company_response_with_counts

    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    fresh_company, fresh_membership = await lock_company_for_manager(
        db,
        company_id=context.company.id,
        membership_id=context.membership.id,
        user_id=context.membership.user_id,
        session_id=context.session.id if context.session is not None else None,
    )
    await ledger_service.delete_bank_account(
        db, company=fresh_company, bank_account_pk=bank_account_id
    )
    return await _company_response_with_counts(db, fresh_company, fresh_membership)
