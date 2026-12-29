"""Company bank, brokerage, and foreign-account CRUD with automatic 1960 GL provisioning."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today
from myntos.domain.bank import camt
from myntos.domain.faktura import kid as faktura_kid
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.bankkonto import (
    format_bank_account,
    validate_bank_account,
    validate_bic,
    validate_external_account,
    validate_iban,
)
from myntos.domain.ledger.chart import BANK_ACCOUNT, CASH_ACCOUNT, CREDIT_CARD_ACCOUNT
from myntos.domain.ledger.company_submodels import (
    EXTERNAL_BANK_ACCOUNT_KINDS,
    BankAccountKind,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    BankAccountNotFoundError,
    CompanyNotFoundError,
    DuplicateBankAccountError,
    InactiveAccountError,
    InvalidBankAccountError,
    PrimaryBankAccountRequiredError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountGrouping,
    AccountType,
    Company,
    CompanyBankAccount,
    FinancialYear,
)

from ._common import _MAX_PG_INT32, UNSET, _UnsetType

# --- Bank accounts --------------------------------------------------------------
#
# A company may hold standard 11-digit Norwegian bank accounts (default GL 1920)
# as well as brokerage cash accounts (e.g. Nordnet, DNB Markets, Pareto, Saxo,
# IBKR), foreign bank accounts, and other deposit/client accounts automatically
# backed by sub-accounts under NS 4102 1960 (1960, 1961, 1962, ...).
#
# Everything here filters on ``company.id`` for the reason docs/company-isolation.md
# gives: passing the membership check says the caller may open *a* set of books,
# and two companies in the same account both pass it.

_DEFAULT_KIND_DESCRIPTIONS: dict[str, str] = {
    BankAccountKind.AKSJEMEGLER.value: "Aksjemeglerkonto",
    BankAccountKind.UTENLANDSK_BANK.value: "Utenlandsk bankkonto",
    BankAccountKind.ANNET.value: "Annen innskuddskonto",
}

# Candidate GL account range for auto-provisioned broker, foreign, and other
# deposit accounts: NS 4102 1960..1969 first (matching Norwegian practice and
# Fiken), falling back to 1970..1989 when a company holds more than ten.
_AUTO_1960_RANGE: tuple[str, ...] = tuple(str(n) for n in range(1960, 1990))
_AUTO_CREATABLE_BANK_RANGES: frozenset[str] = frozenset(
    {*(str(n) for n in range(1921, 1930)), *_AUTO_1960_RANGE}
)
_ACCOUNT_SEPARATORS_RE = re.compile(r"[\s.\-]")
_IBAN_CANDIDATE_PREFIX_RE = re.compile(r"^[A-Z]{2}\d{2}", re.ASCII)


def _looks_like_iban_candidate(raw_value: str) -> bool:
    compact = _ACCOUNT_SEPARATORS_RE.sub("", raw_value.strip()).upper()
    return bool(_IBAN_CANDIDATE_PREFIX_RE.match(compact) and len(compact) >= 15)


async def _lock_company_bank_accounts(db: AsyncSession, company: Company) -> None:
    """Serialize company bank-account mutations and reload ``company.bank_accounts``."""
    locked = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .options(selectinload(Company.bank_accounts))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")


async def get_bank_account(
    db: AsyncSession, *, company: Company, bank_account_pk: int
) -> CompanyBankAccount:
    """One of this company's accounts, or :class:`BankAccountNotFoundError`.

    ``WHERE id = :id AND company_id = :company``, never ``db.get``: the id is
    sequential and belongs to the whole installation, so a lookup by primary key
    alone would answer with the company next door's account number.
    """
    if bank_account_pk < 1 or bank_account_pk > _MAX_PG_INT32:
        raise BankAccountNotFoundError("kontonummeret finnes ikke på dette selskapet")
    account = await db.scalar(
        select(CompanyBankAccount)
        .where(
            CompanyBankAccount.id == bank_account_pk,
            CompanyBankAccount.company_id == company.id,
        )
        .execution_options(populate_existing=True)
    )
    if account is None:
        raise BankAccountNotFoundError("kontonummeret finnes ikke på dette selskapet")
    return account


def _held_by(company: Company, number: str, *, except_pk: int | None = None) -> bool:
    return any(held.account == number and held.id != except_pk for held in company.bank_accounts)


def _validate_account_kind(raw: str) -> BankAccountKind:
    cleaned = raw.strip().lower()
    try:
        return BankAccountKind(cleaned)
    except ValueError:
        raise InvalidBankAccountError(
            f"ukjent kontotype «{raw}». Velg norsk_bank, aksjemegler, utenlandsk_bank eller annet"
        ) from None


def _validate_currency(raw: str) -> str:
    cleaned = raw.strip().upper()
    if cleaned not in camt.SUPPORTED_STATEMENT_CURRENCIES:
        raise InvalidBankAccountError(f"valutaen «{raw}» støttes ikke for bank- eller meglerkonto")
    return cleaned


def _gl_description_for(*, account_kind: str, label: str | None, currency: str) -> str:
    base = (label or "").strip() or _DEFAULT_KIND_DESCRIPTIONS.get(account_kind, "Bankinnskudd")
    if currency != "NOK" and currency.upper() not in base.upper():
        base = f"{base} ({currency})"
    return base[:255]


async def _create_bank_gl_account(
    db: AsyncSession,
    *,
    company: Company,
    number: str,
    description: str,
) -> Account:
    """Create a 19xx GL account marked ``is_bank_account=True`` with 1920 SAF-T grouping."""
    # Lock open FinancialYear rows FOR SHARE in ascending order (preserving
    # canonical Company -> FinancialYear order after _lock_company_bank_accounts)
    # so concurrent close_year cannot close a year while groupings are added.
    years = list(
        await db.scalars(
            select(FinancialYear.year)
            .where(FinancialYear.company_id == company.id, FinancialYear.closed_at.is_(None))
            .order_by(FinancialYear.year.asc())
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    )
    account = Account(
        company_id=company.id,
        account_number=number,
        description=description,
        account_type=AccountType.EIENDEL,
        created_date=oslo_today(),
        is_active=True,
        is_bank_account=True,
    )
    db.add(account)
    await db.flush()

    for year in years:
        db.add(
            AccountGrouping(
                account_id=account.id,
                financial_year=year,
                grouping_category="balanseverdiForOmloepsmiddel",
                grouping_code="1920",
            )
        )
    await db.flush()
    return account


async def _resolve_or_provision_gl_account(
    db: AsyncSession,
    *,
    company: Company,
    account_kind: str,
    label: str | None,
    currency: str,
    requested_gl_number: str | None,
) -> str | None:
    """Resolve an explicit GL account or auto-allocate the next free 1960 sub-account."""
    cleaned_req = (requested_gl_number or "").strip() or None
    if cleaned_req is not None:
        number = kontoplan.validate_number(cleaned_req)
        existing = await db.scalar(
            select(Account).where(
                Account.company_id == company.id,
                Account.account_number == number,
            )
        )
        if existing is not None:
            if not existing.is_active:
                raise InactiveAccountError(
                    f"hovedbokskonto {number} er deaktivert. Aktiver den i kontoplanen først"
                )
            if existing.account_type not in {
                AccountType.EIENDEL,
                AccountType.GJELD,
            } or existing.account_number in {CASH_ACCOUNT, CREDIT_CARD_ACCOUNT}:
                raise InvalidBankAccountError(
                    f"konto {number} ({existing.description}) er ikke en balansekonto for bank "
                    "eller driftskreditt. Velg en eiendels- eller gjeldskonto (for eksempel "
                    "1920, 1960 eller 2390)"
                )
            kontoplan.check_may_be_bank(existing)
            if existing.account_number != BANK_ACCOUNT:
                existing.is_bank_account = True
                await db.flush()
            return existing.account_number
        if number in _AUTO_CREATABLE_BANK_RANGES:
            created = await _create_bank_gl_account(
                db,
                company=company,
                number=number,
                description=_gl_description_for(
                    account_kind=account_kind, label=label, currency=currency
                ),
            )
            return created.account_number
        raise AccountNotFoundError(
            f"finner ikke hovedbokskonto {number} i kontoplanen. Opprett kontoen under "
            "Kontoplan, eller velg en ledig konto i 1960-serien"
        )

    if account_kind not in EXTERNAL_BANK_ACCOUNT_KINDS:
        return None

    existing_numbers = set(
        await db.scalars(select(Account.account_number).where(Account.company_id == company.id))
    )
    mapped_numbers = {
        held.ledger_account_number for held in company.bank_accounts if held.ledger_account_number
    }
    taken = existing_numbers | mapped_numbers
    chosen_number = next((num for num in _AUTO_1960_RANGE if num not in taken), None)
    if chosen_number is None:
        raise InvalidBankAccountError(
            "alle standard underkontoer under 1960 (1960-1989) er i bruk. Opprett en ny "
            "balansekonto i kontoplanen og oppgi kontonummeret manuelt"
        )
    created = await _create_bank_gl_account(
        db,
        company=company,
        number=chosen_number,
        description=_gl_description_for(account_kind=account_kind, label=label, currency=currency),
    )
    return created.account_number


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
    account_kind: str = BankAccountKind.NORSK_BANK.value,
    label: str | None = None,
    iban: str | None = None,
    bic: str | None = None,
    currency: str = "NOK",
    ledger_account_number: str | None = None,
    is_primary: bool = False,
    ocr_enabled: bool = False,
    ocr_kid_format: str = faktura_kid.DEFAULT_KID_FORMAT,
    ocr_kid_length: int | _UnsetType | None = UNSET,
    ocr_kid_modulus: str = faktura_kid.DEFAULT_KID_MODULUS,
) -> CompanyBankAccount:
    """Add a bank, brokerage (1960), foreign bank (1960), or other deposit account.

    For ``norsk_bank``, the first Norwegian account added is automatically
    promoted to primary when no primary account exists yet. For ``aksjemegler``
    (e.g. Nordnet) and ``annet``, the account is never promoted to primary for
    invoicing and automatically receives the next available ``1960``-series GL
    account (``1960``, ``1961``, ``1962``, ...) marked ``is_bank_account=True``.
    """
    kind = _validate_account_kind(account_kind)
    norm_currency = _validate_currency(currency)
    cleaned_label = (label or "").replace("\x00", "").strip() or None

    if kind is not BankAccountKind.NORSK_BANK and ocr_enabled:
        raise InvalidBankAccountError("OCR/KID-avtale støttes bare for norske bankkontoer")
    if kind in {BankAccountKind.AKSJEMEGLER, BankAccountKind.ANNET} and is_primary:
        raise InvalidBankAccountError(
            "en aksjemegler- eller annen innskuddskonto kan ikke være hovedkonto for faktura"
        )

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

    normalised_bic = validate_bic(bic) if (bic and bic.strip()) else None
    await _lock_company_bank_accounts(db, company)

    if kind is BankAccountKind.NORSK_BANK:
        number = validate_bank_account(account)
        normalised_iban = validate_iban(iban) if (iban and iban.strip()) else None
        if _held_by(company, number):
            raise DuplicateBankAccountError(
                f"selskapet har allerede kontonummer {format_bank_account(number)}"
            )
    else:
        # Validate non-empty inputs before provisioning a GL account so a bad
        # IBAN/account ref never leaves an orphan 196x row behind.
        preview_ref, normalised_iban = validate_external_account(
            account,
            account_kind=kind.value,
            iban=iban,
            label=cleaned_label,
            fallback_code="1960",
        )
        if kind is BankAccountKind.UTENLANDSK_BANK and is_primary and normalised_iban is None:
            raise InvalidBankAccountError(
                "en utenlandsk bankkonto må ha gyldig IBAN for å kunne være hovedkonto for faktura"
            )
        number = preview_ref

    has_existing_primary = any(held.is_primary for held in company.bank_accounts)
    if kind is BankAccountKind.NORSK_BANK:
        wants_primary = is_primary or not has_existing_primary
    elif kind is BankAccountKind.UTENLANDSK_BANK:
        wants_primary = is_primary and normalised_iban is not None
    else:
        wants_primary = False

    # Mutate/insert strictly INSIDE the savepoint so SQLAlchemy's begin_nested()
    # snapshot autoflush cannot flush the candidate row into the outer
    # transaction before SAVEPOINT is issued, and so any newly provisioned 196x
    # GL account rolls back atomically on duplicate collision.
    try:
        async with db.begin_nested():
            resolved_gl = await _resolve_or_provision_gl_account(
                db,
                company=company,
                account_kind=kind.value,
                label=cleaned_label,
                currency=norm_currency,
                requested_gl_number=ledger_account_number,
            )
            if kind is not BankAccountKind.NORSK_BANK:
                number, normalised_iban = validate_external_account(
                    account,
                    account_kind=kind.value,
                    iban=iban,
                    label=cleaned_label,
                    fallback_code=resolved_gl or number,
                )
                if _held_by(company, number):
                    raise DuplicateBankAccountError(
                        f"selskapet har allerede kontonummer {format_bank_account(number)}"
                    )
            # Inserted unmarked whatever the answer, and promoted afterwards.
            # Carrying the flag into the INSERT would put a second marked row
            # in the table for the length of one statement, because the unit of
            # work writes inserts before updates -- and the index does not care
            # that the update was coming.
            added = CompanyBankAccount(
                company_id=company.id,
                account=number,
                account_kind=kind.value,
                label=cleaned_label,
                iban=normalised_iban,
                bic=normalised_bic,
                currency=norm_currency,
                ledger_account_number=resolved_gl,
                is_primary=False,
                ocr_enabled=ocr_enabled if kind is BankAccountKind.NORSK_BANK else False,
                ocr_kid_format=kid_cfg.kid_format,
                ocr_kid_length=kid_cfg.kid_length,
                ocr_kid_modulus=kid_cfg.modulus,
            )
            db.add(added)
            await db.flush()
    except IntegrityError as err:
        raise DuplicateBankAccountError(
            f"selskapet har allerede kontonummer {format_bank_account(number)}"
        ) from err
    if added not in company.bank_accounts:
        company.bank_accounts.append(added)
    if wants_primary:
        await _make_primary(db, company, added)
    return added


async def update_bank_account(
    db: AsyncSession,
    *,
    company: Company,
    bank_account_pk: int,
    account: str | None = None,
    account_kind: str | None = None,
    label: str | None = None,
    iban: str | None = None,
    bic: str | None = None,
    currency: str | None = None,
    ledger_account_number: str | _UnsetType | None = UNSET,
    is_primary: bool | None = None,
    ocr_enabled: bool | None = None,
    ocr_kid_format: str | None = None,
    ocr_kid_length: int | _UnsetType | None = UNSET,
    ocr_kid_modulus: str | None = None,
) -> CompanyBankAccount:
    """Correct an account, rename it, update IBAN/BIC/currency/GL, or make it primary."""
    await _lock_company_bank_accounts(db, company)
    held = await get_bank_account(db, company=company, bank_account_pk=bank_account_pk)
    next_kind = (
        _validate_account_kind(account_kind)
        if account_kind is not None
        else BankAccountKind(getattr(held, "account_kind", BankAccountKind.NORSK_BANK.value))
    )
    next_currency = _validate_currency(currency) if currency is not None else held.currency
    next_label = label.replace("\x00", "").strip() or None if label is not None else held.label

    if next_kind is not BankAccountKind.NORSK_BANK and ocr_enabled is True:
        raise InvalidBankAccountError("OCR/KID-avtale støttes bare for norske bankkontoer")
    if next_kind in {BankAccountKind.AKSJEMEGLER, BankAccountKind.ANNET} and (
        is_primary is True or (held.is_primary and is_primary is not False)
    ):
        raise InvalidBankAccountError(
            "en aksjemegler- eller annen innskuddskonto kan ikke være hovedkonto for faktura"
        )

    next_iban = (validate_iban(iban) if iban.strip() else None) if iban is not None else held.iban
    next_account = held.account
    needs_gl_fallback = False

    if (
        account is not None
        or account_kind is not None
        or (iban is not None and next_kind is BankAccountKind.UTENLANDSK_BANK)
    ):
        raw_acct = account if account is not None else held.account
        if next_kind is BankAccountKind.NORSK_BANK:
            number = validate_bank_account(raw_acct)
        else:
            iban_for_validation = next_iban
            if next_kind is BankAccountKind.UTENLANDSK_BANK:
                same_as_stored_iban = held.iban is not None and held.account == held.iban
                if (
                    account is not None
                    and iban is None
                    and same_as_stored_iban
                    and _looks_like_iban_candidate(raw_acct)
                ):
                    # Updating a foreign bank account created from an IBAN alone via
                    # ``account`` (omitting ``iban``): let validate_external_account
                    # derive and sync ``next_iban`` from the new IBAN instead of
                    # colliding with stale ``held.iban``.
                    iban_for_validation = None
                elif (
                    account is None
                    and iban is not None
                    and next_iban is not None
                    and same_as_stored_iban
                ):
                    # Symmetric update: patching only ``iban`` on a foreign account
                    # whose ``account`` mirrored the old IBAN keeps both synced.
                    raw_acct = next_iban
            needs_gl_fallback = (
                next_kind in {BankAccountKind.AKSJEMEGLER, BankAccountKind.ANNET}
                and not raw_acct.strip()
            )
            number, next_iban = validate_external_account(
                raw_acct,
                account_kind=next_kind.value,
                iban=iban_for_validation,
                label=next_label,
                fallback_code=held.ledger_account_number or "1960",
            )
        if not needs_gl_fallback and _held_by(company, number, except_pk=held.id):
            raise DuplicateBankAccountError(
                f"selskapet har allerede kontonummer {format_bank_account(number)}"
            )
        next_account = number

    will_be_primary = is_primary is True or (held.is_primary and is_primary is not False)
    if next_kind is BankAccountKind.UTENLANDSK_BANK and will_be_primary and next_iban is None:
        raise InvalidBankAccountError(
            "en utenlandsk bankkonto må ha gyldig IBAN for å kunne være hovedkonto for faktura"
        )

    next_bic = (validate_bic(bic) if bic.strip() else None) if bic is not None else held.bic

    next_kid_cfg: faktura_kid.KidConfig | None = None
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
            next_kid_cfg = faktura_kid.validate_config(
                kid_format=next_format,
                kid_length=next_length,
                modulus=next_modulus,
            )
        except ValueError as err:
            raise InvalidBankAccountError(str(err)) from err

    if is_primary is False and held.is_primary:
        raise PrimaryBankAccountRequiredError(
            "et selskap med kontoer har alltid en hovedkonto. Gjør en annen konto til "
            "hovedkonto i stedet, så flytter merkingen seg dit"
        )

    # Apply GL provisioning and field mutations strictly INSIDE the savepoint
    # BEFORE _make_primary flushes: mutating ``held`` before ``begin_nested()``
    # triggers SQLAlchemy's snapshot autoflush in the outer transaction, which
    # bypasses the savepoint and poisons the session on IntegrityError.
    try:
        async with db.begin_nested():
            was_external = (
                getattr(held, "account_kind", BankAccountKind.NORSK_BANK.value)
                in EXTERNAL_BANK_ACCOUNT_KINDS
            )
            next_gl = held.ledger_account_number
            if not isinstance(ledger_account_number, _UnsetType):
                cleaned_gl = (ledger_account_number or "").strip() or None
                if cleaned_gl is None:
                    if next_kind.value in EXTERNAL_BANK_ACCOUNT_KINDS:
                        if (
                            was_external
                            and held.ledger_account_number is not None
                            and held.ledger_account_number != BANK_ACCOUNT
                        ):
                            next_gl = held.ledger_account_number
                        else:
                            next_gl = await _resolve_or_provision_gl_account(
                                db,
                                company=company,
                                account_kind=next_kind.value,
                                label=next_label,
                                currency=next_currency,
                                requested_gl_number=None,
                            )
                    else:
                        next_gl = None
                else:
                    next_gl = await _resolve_or_provision_gl_account(
                        db,
                        company=company,
                        account_kind=next_kind.value,
                        label=next_label,
                        currency=next_currency,
                        requested_gl_number=cleaned_gl,
                    )
            elif next_kind.value in EXTERNAL_BANK_ACCOUNT_KINDS and (
                held.ledger_account_number is None
                or (not was_external and held.ledger_account_number == BANK_ACCOUNT)
            ):
                # Switching a Norwegian bank account (defaulting to 1920) into
                # a broker, foreign, or other deposit account without naming a
                # GL account provisions a dedicated 1960 sub-account, matching
                # add_bank_account.
                next_gl = await _resolve_or_provision_gl_account(
                    db,
                    company=company,
                    account_kind=next_kind.value,
                    label=next_label,
                    currency=next_currency,
                    requested_gl_number=None,
                )

            if needs_gl_fallback:
                next_account, next_iban = validate_external_account(
                    "",
                    account_kind=next_kind.value,
                    iban=next_iban,
                    label=next_label,
                    fallback_code=next_gl or "1960",
                )
                if _held_by(company, next_account, except_pk=held.id):
                    raise DuplicateBankAccountError(
                        f"selskapet har allerede kontonummer {format_bank_account(next_account)}"
                    )

            held.account = next_account
            held.account_kind = next_kind.value
            held.currency = next_currency
            if label is not None:
                held.label = next_label
            held.iban = next_iban
            if bic is not None:
                held.bic = next_bic
            held.ledger_account_number = next_gl

            if next_kind is not BankAccountKind.NORSK_BANK:
                held.ocr_enabled = False
            elif ocr_enabled is not None:
                held.ocr_enabled = ocr_enabled

            if next_kid_cfg is not None:
                held.ocr_kid_format = next_kid_cfg.kid_format
                held.ocr_kid_length = next_kid_cfg.kid_length
                held.ocr_kid_modulus = next_kid_cfg.modulus

            await db.flush()
    except IntegrityError as err:
        raise DuplicateBankAccountError(
            f"selskapet har allerede kontonummer {format_bank_account(next_account)}"
        ) from err
    if is_primary is True:
        await _make_primary(db, company, held)
    return held


async def delete_bank_account(db: AsyncSession, *, company: Company, bank_account_pk: int) -> None:
    """Remove an account. Issued documents keep theirs.

    Deleting the primary promotes the oldest remaining invoice-eligible account
    (preferring Norwegian bank accounts first), never promoting a brokerage or
    other non-invoice cash account to primary.
    """
    await _lock_company_bank_accounts(db, company)
    held = await get_bank_account(db, company=company, bank_account_pk=bank_account_pk)
    was_primary = held.is_primary
    company.bank_accounts.remove(held)
    await db.flush()
    if was_primary and company.bank_accounts:
        eligible = [acct for acct in company.bank_accounts if acct.is_invoice_eligible]
        if eligible:
            norwegian = [
                acct
                for acct in eligible
                if getattr(acct, "account_kind", BankAccountKind.NORSK_BANK.value)
                == BankAccountKind.NORSK_BANK.value
            ]
            pool = norwegian or eligible
            oldest = min(pool, key=lambda account: account.id)
            await _make_primary(db, company, oldest)
