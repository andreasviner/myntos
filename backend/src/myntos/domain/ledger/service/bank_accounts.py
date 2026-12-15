"""Company bank account CRUD and primary-account promotion."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura import kid as faktura_kid
from myntos.domain.ledger.bankkonto import (
    format_bank_account,
    validate_bank_account,
    validate_bic,
    validate_iban,
)
from myntos.domain.ledger.errors import (
    BankAccountNotFoundError,
    DuplicateBankAccountError,
    InvalidBankAccountError,
    PrimaryBankAccountRequiredError,
)
from myntos.domain.ledger.models import Company, CompanyBankAccount

from ._common import UNSET, _UnsetType

# --- Bank accounts --------------------------------------------------------------
#
# A company is paid into as many accounts as its bank gave it, and which one an
# invoice names is a per-invoice choice with a per-company default. Everything
# here filters on ``company.id`` for the reason docs/company-isolation.md gives:
# passing the membership check says the caller may open *a* set of books, and
# two companies in the same account both pass it.


async def get_bank_account(
    db: AsyncSession, *, company: Company, bank_account_pk: int
) -> CompanyBankAccount:
    """One of this company's accounts, or :class:`BankAccountNotFoundError`.

    ``WHERE id = :id AND company_id = :company``, never ``db.get``: the id is
    sequential and belongs to the whole installation, so a lookup by primary key
    alone would answer with the company next door's account number.
    """
    account = await db.scalar(
        select(CompanyBankAccount).where(
            CompanyBankAccount.id == bank_account_pk,
            CompanyBankAccount.company_id == company.id,
        )
    )
    if account is None:
        raise BankAccountNotFoundError("kontonummeret finnes ikke på dette selskapet")
    return account


def _held_by(company: Company, number: str, *, except_pk: int | None = None) -> bool:
    return any(held.account == number and held.id != except_pk for held in company.bank_accounts)


async def _make_primary(db: AsyncSession, company: Company, account: CompanyBankAccount) -> None:
    """Promote one account and demote the rest: demotion first, in its own flush.

    Two flushes and not one, and that is the whole point. The partial unique
    index is checked statement by statement, so an instant where two rows carry
    the flag is a violation even though the same flush would have cleared it a
    statement later. The unit of work orders UPDATEs by primary key, so a single
    flush is free to write the promotion before the demotion, which is exactly
    what happens when the marking moves *back* to an older account, and it is
    what this used to do.

    The index stays the backstop for two requests racing. This is what keeps the
    ordinary case from meeting it.
    """
    for held in company.bank_accounts:
        if held is not account:
            held.is_primary = False
    await db.flush()
    account.is_primary = True
    await db.flush()


async def add_bank_account(
    db: AsyncSession,
    *,
    company: Company,
    account: str,
    label: str | None = None,
    iban: str | None = None,
    bic: str | None = None,
    is_primary: bool = False,
    ocr_enabled: bool = False,
    ocr_kid_format: str = faktura_kid.DEFAULT_KID_FORMAT,
    ocr_kid_length: int | None | _UnsetType = UNSET,
    ocr_kid_modulus: str = faktura_kid.DEFAULT_KID_MODULUS,
) -> CompanyBankAccount:
    """Add a kontonummer to the company.

    The first account added is always the primary whatever the caller asked for:
    a company with accounts and no default is a company whose next invoice has
    nowhere to be paid, and nobody would have chosen that on purpose.

    The number (and optional IBAN/BIC) is checked before it is stored, because
    it leaves the building on every invoice and an issued salgsdokument can only
    be corrected with a kreditnota: see :mod:`myntos.domain.ledger.bankkonto`.
    """
    number = validate_bank_account(account)
    if _held_by(company, number):
        raise DuplicateBankAccountError(
            f"selskapet har allerede kontonummer {format_bank_account(number)}"
        )
    normalised_iban = validate_iban(iban) if (iban and iban.strip()) else None
    normalised_bic = validate_bic(bic) if (bic and bic.strip()) else None
    resolved_length: int | None = (
        faktura_kid.DEFAULT_OPAQUE_LENGTH
        if isinstance(ocr_kid_length, _UnsetType) and ocr_kid_format.strip().lower() == "unik"
        else (None if isinstance(ocr_kid_length, _UnsetType) else ocr_kid_length)
    )
    try:
        kid_cfg = faktura_kid.validate_config(
            kid_format=ocr_kid_format,
            kid_length=resolved_length,
            modulus=ocr_kid_modulus,
        )
    except ValueError as err:
        raise InvalidBankAccountError(str(err)) from err
    # Read before the append, so it counts the accounts as they were.
    wants_primary = is_primary or not company.bank_accounts
    # Inserted unmarked whatever the answer, and promoted afterwards. Carrying
    # the flag into the INSERT would put a second marked row in the table for
    # the length of one statement, because the unit of work writes inserts
    # before updates -- and the index does not care that the update was coming.
    added = CompanyBankAccount(
        account=number,
        label=(label or "").strip() or None,
        iban=normalised_iban,
        bic=normalised_bic,
        is_primary=False,
        ocr_enabled=ocr_enabled,
        ocr_kid_format=kid_cfg.kid_format,
        ocr_kid_length=kid_cfg.kid_length,
        ocr_kid_modulus=kid_cfg.modulus,
    )
    company.bank_accounts.append(added)
    await db.flush()
    if wants_primary:
        await _make_primary(db, company, added)
    return added


async def update_bank_account(
    db: AsyncSession,
    *,
    company: Company,
    bank_account_pk: int,
    account: str | None = None,
    label: str | None = None,
    iban: str | None = None,
    bic: str | None = None,
    is_primary: bool | None = None,
    ocr_enabled: bool | None = None,
    ocr_kid_format: str | None = None,
    ocr_kid_length: int | None | _UnsetType = UNSET,
    ocr_kid_modulus: str | None = None,
) -> CompanyBankAccount:
    """Correct an account, rename it, update IBAN/BIC, or make it the default.

    Every field omitted is left alone, as everywhere else in this module. An
    empty ``label``, ``iban``, or ``bic`` clears the field; an empty ``account``
    is not accepted, because an account row with no number is not a thing that
    can exist: deleting it is.

    ``is_primary=False`` is refused on the account that currently is primary,
    and accepted everywhere else. That asymmetry is not a nicety: a form
    resubmitting every field it shows must go on working, and the only way to
    move the marking is to promote the account it should move *to*.
    """
    held = await get_bank_account(db, company=company, bank_account_pk=bank_account_pk)
    if account is not None:
        number = validate_bank_account(account)
        if _held_by(company, number, except_pk=held.id):
            raise DuplicateBankAccountError(
                f"selskapet har allerede kontonummer {format_bank_account(number)}"
            )
        held.account = number
    if label is not None:
        held.label = label.strip() or None
    if iban is not None:
        held.iban = validate_iban(iban) if iban.strip() else None
    if bic is not None:
        held.bic = validate_bic(bic) if bic.strip() else None
    if ocr_enabled is not None:
        held.ocr_enabled = ocr_enabled
    if ocr_kid_format is not None or ocr_kid_length is not UNSET or ocr_kid_modulus is not None:
        next_format = (
            ocr_kid_format
            if ocr_kid_format is not None
            else (getattr(held, "ocr_kid_format", None) or faktura_kid.DEFAULT_KID_FORMAT)
        )
        next_length: int | None = (
            getattr(held, "ocr_kid_length", None)
            if isinstance(ocr_kid_length, _UnsetType)
            else ocr_kid_length
        )
        next_modulus = (
            ocr_kid_modulus
            if ocr_kid_modulus is not None
            else (getattr(held, "ocr_kid_modulus", None) or faktura_kid.DEFAULT_KID_MODULUS)
        )
        try:
            kid_cfg = faktura_kid.validate_config(
                kid_format=next_format,
                kid_length=next_length,
                modulus=next_modulus,
            )
        except ValueError as err:
            raise InvalidBankAccountError(str(err)) from err
        held.ocr_kid_format = kid_cfg.kid_format
        held.ocr_kid_length = kid_cfg.kid_length
        held.ocr_kid_modulus = kid_cfg.modulus
    if is_primary is not None:
        if is_primary:
            await _make_primary(db, company, held)
        elif held.is_primary:
            raise PrimaryBankAccountRequiredError(
                "et selskap med kontoer har alltid én hovedkonto. Gjør en annen konto til "
                "hovedkonto i stedet, så flytter merkingen seg dit"
            )
    await db.flush()
    return held


async def delete_bank_account(db: AsyncSession, *, company: Company, bank_account_pk: int) -> None:
    """Remove an account. Issued documents keep theirs.

    Nothing is archived and nothing is refused, because nothing is lost: a
    salgsdokument snapshots the number it was issued with
    (``SalesDocument.seller_bank_account``), and the key a *draft* holds is
    ``ON DELETE SET NULL``, so a draft pointed at a closed account falls back to
    the primary the next time it is saved rather than breaking.

    Deleting the primary promotes the oldest account that is left. A company can
    end up with no accounts at all (that is the state it was created in), but it
    must never end up with several and no default.
    """
    held = await get_bank_account(db, company=company, bank_account_pk=bank_account_pk)
    was_primary = held.is_primary
    company.bank_accounts.remove(held)
    await db.flush()
    if was_primary and company.bank_accounts:
        oldest = min(company.bank_accounts, key=lambda account: account.id)
        await _make_primary(db, company, oldest)
