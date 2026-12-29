"""Company setup, profile editing, Enhetsregisteret snapshots, and ownership."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.altinn.errors import SystemUserOrgnrMismatchError
from myntos.domain.identity.models import CompanyMembership, Organization, OrganizationRole, User
from myntos.domain.ledger.bankkonto import validate_bank_account
from myntos.domain.ledger.chart import (
    CASH_JOURNAL_DESCRIPTION,
    CASH_JOURNAL_ID,
    CASH_JOURNAL_TYPE,
    STANDARD_ACCOUNTS,
    STANDARD_TAX_CODES,
)
from myntos.domain.ledger.errors import (
    CompanyAlreadyClaimedError,
    CompanyNotFoundError,
    CompanyOrgnrLockedError,
    CompanyOrgnrRequiredError,
    DuplicateCompanyError,
    InvalidFirstFinancialYearError,
    InvalidOrgnrError,
    InvalidRecurringSetupError,
    InvalidVatPeriodError,
    NotAuthorizedForPartyError,
    PrivateAddressRequiredError,
    TestCompanyForbiddenError,
    TestCompanyLimitError,
)
from myntos.domain.ledger.models import (
    PRIVATE_ORG_FORM,
    Account,
    Company,
    CompanyBankAccount,
    Journal,
    TaxCode,
    TaxRate,
)
from myntos.domain.ledger.orgnr import require_company_orgnr, validate_orgnr
from myntos.domain.ledger.test_company import (
    MAX_TEST_COMPANIES_PER_USER,
    TEST_ADDRESS_LINE,
    TEST_BANK_ACCOUNT,
    TEST_CITY,
    TEST_POSTAL_CODE,
    generate_test_company_name,
    next_synthetic_orgnr,
    require_non_test_company,
)
from myntos.domain.mottak.allocation import ensure_inbox_address

from ._common import (
    _MAX_PG_INT32,
    FIRST_FINANCIAL_YEAR_MAX,
    FIRST_FINANCIAL_YEAR_MIN,
    _seeded_tax_rate_valid_from,
)
from .company_register import (
    REGISTER_FIELDS as REGISTER_FIELDS,
)
from .company_register import (
    get_register_snapshot as get_register_snapshot,
)
from .company_register import (
    refresh_company_from_register as refresh_company_from_register,
)
from .company_register import (
    store_register_snapshot as store_register_snapshot,
)
from .financial_years import _open_financial_year

# --- Companies ------------------------------------------------------------------


async def create_company(
    db: AsyncSession,
    *,
    organization: Organization,
    created_by_user_id: int,
    orgnr: str | None = None,
    name: str | None = None,
    first_financial_year: int,
    address_line: str | None = None,
    postal_code: str | None = None,
    city: str | None = None,
    vat_registered: bool = False,
    in_foretaksregisteret: bool = False,
    organisation_form: str | None = None,
    bank_account: str | None = None,
    is_private: bool = False,
    is_test: bool = False,
    allow_over_test_cap: bool = False,
) -> Company:
    """Create a company, private-person profile, or practice test company (*testforetak*).

    Seeding the kontoplan, the VAT codes and the first financial year here
    rather than on first use is what lets a new user record a payment or issue
    an invoice as their first action. An empty set of books would otherwise be
    a dead end: the register needs an account to post to, and asking someone to
    build a chart of accounts before their first receipt is how bookkeeping
    software loses them.

    **Test companies (``is_test=True``):** creates blank practice books with an
    auto-generated fictional Norwegian example name (when omitted), a unique
    MOD-11-valid synthetic ``999xxxxxx`` organisation number, a synthetic bank
    account so invoicing works right away, and no ``@myntos.no`` inbound email
    address. Every external transmission, filing, live bank integration, and
    billing path is blocked by :func:`require_non_test_company`.

    **Private individuals without an organisasjonsnummer:** pass ``orgnr=None``
    (or ``is_private=True`` / ``organisation_form="PRIVAT"``) together with a
    name and address. VAT registration and Foretaksregisteret are strictly
    disallowed because Norwegian law restricts both to registered businesses
    with a 9-digit orgnr.

    **Only the creator gets access**, as its owner. Nobody else on the account
    is added, not even another account owner: a new set of books is private
    until somebody is invited to it, and sharing is a thing you do rather than a
    thing that happens. That is the whole point of access being per company, and
    it is why colleagues are invited to *this* company rather than to the
    account.
    """
    if (
        first_financial_year < FIRST_FINANCIAL_YEAR_MIN
        or first_financial_year > FIRST_FINANCIAL_YEAR_MAX
    ):
        raise InvalidFirstFinancialYearError(
            f"første regnskapsår må være mellom {FIRST_FINANCIAL_YEAR_MIN} og "
            f"{FIRST_FINANCIAL_YEAR_MAX}"
        )

    cleaned_orgnr = orgnr.strip() if isinstance(orgnr, str) else None
    cleaned_org_form = (organisation_form or "").replace("\x00", "").strip()
    form_upper = cleaned_org_form.upper()
    cleaned_name = (name or "").replace("\x00", "").strip()

    normalised: str | None
    resolved_form: str | None
    auto_generated_orgnr = False
    taken_orgnrs: set[str] = set()
    resolved_address = address_line.replace("\x00", "").strip() or None if address_line else None
    resolved_postal_code = postal_code.replace("\x00", "").strip() or None if postal_code else None
    resolved_city = city.replace("\x00", "").strip() or None if city else None
    resolved_bank_account = bank_account

    if is_test:
        if not allow_over_test_cap:
            from myntos.auth.oauth_models import SandboxCompany

            # Serialize concurrent test-company creations per user so the cap
            # cannot be exceeded via parallel requests.
            await db.scalar(select(User.id).where(User.id == created_by_user_id).with_for_update())
            sandbox_ids = select(SandboxCompany.company_id).scalar_subquery()
            active_test_count = len(
                (
                    await db.scalars(
                        select(Company.id)
                        .join(CompanyMembership, CompanyMembership.company_id == Company.id)
                        .where(
                            CompanyMembership.user_id == created_by_user_id,
                            Company.is_test.is_(True),
                            Company.closed_at.is_(None),
                            Company.id.not_in(sandbox_ids),
                        )
                    )
                ).all()
            )
            if active_test_count >= MAX_TEST_COMPANIES_PER_USER:
                raise TestCompanyLimitError(
                    f"du kan ha maks {MAX_TEST_COMPANIES_PER_USER} aktive testforetak samtidig. "
                    "Slett et eksisterende testforetak før du oppretter et nytt."
                )

        wants_private = is_private or form_upper == PRIVATE_ORG_FORM
        if wants_private:
            if cleaned_orgnr:
                raise InvalidOrgnrError(
                    "privatperson uten organisasjonsnummer skal ikke ha organisasjonsnummer. "
                    "La feltet være tomt, eller opprett et vanlig testforetak"
                )
            if vat_registered:
                raise CompanyOrgnrRequiredError(
                    "privatperson uten organisasjonsnummer kan ikke være registrert i "
                    "Merverdiavgiftsregisteret (mva)"
                )
            if in_foretaksregisteret:
                raise CompanyOrgnrRequiredError(
                    "privatperson uten organisasjonsnummer kan ikke være registrert "
                    "i Foretaksregisteret"
                )
            normalised = None
            resolved_form = PRIVATE_ORG_FORM
        else:
            resolved_form = (
                form_upper if form_upper in {"AS", "ENK"} else (cleaned_org_form or "AS")
            )
            if cleaned_orgnr:
                validated = validate_orgnr(cleaned_orgnr)
                if not validated.startswith("999"):
                    raise TestCompanyForbiddenError(
                        "testforetak kan ikke bruke et ekte organisasjonsnummer; "
                        "la feltet stå tomt så tildeles et syntetisk testnummer automatisk"
                    )
                normalised = validated
            else:
                taken_orgnrs = {
                    val
                    for val in (
                        await db.scalars(
                            select(Company.orgnr).where(
                                Company.organization_id == organization.id,
                                Company.orgnr.is_not(None),
                            )
                        )
                    ).all()
                    if val is not None
                }
                normalised = next_synthetic_orgnr(taken_orgnrs)
                auto_generated_orgnr = True

        if not cleaned_name:
            existing_names = list(
                (
                    await db.scalars(
                        select(Company.name).where(
                            Company.organization_id == organization.id,
                            Company.closed_at.is_(None),
                        )
                    )
                ).all()
            )
            cleaned_name = generate_test_company_name(
                existing_names, organisation_form=resolved_form
            )
        if not resolved_address:
            resolved_address = TEST_ADDRESS_LINE
        if not resolved_postal_code:
            resolved_postal_code = TEST_POSTAL_CODE
        if not resolved_city:
            resolved_city = TEST_CITY
        if not resolved_bank_account:
            resolved_bank_account = TEST_BANK_ACCOUNT
        if resolved_form == "AS" and not in_foretaksregisteret:
            in_foretaksregisteret = True
    else:
        wants_private = is_private or form_upper == PRIVATE_ORG_FORM or orgnr is None
        if wants_private:
            if cleaned_orgnr:
                raise InvalidOrgnrError(
                    "privatperson uten organisasjonsnummer skal ikke ha organisasjonsnummer. "
                    "La feltet være tomt, eller opprett et vanlig foretak"
                )
            if not resolved_address:
                raise PrivateAddressRequiredError(
                    "privatperson uten organisasjonsnummer må oppgi gateadresse"
                )
            if vat_registered:
                raise CompanyOrgnrRequiredError(
                    "privatperson uten organisasjonsnummer kan ikke være registrert i "
                    "Merverdiavgiftsregisteret (mva)"
                )
            if in_foretaksregisteret:
                raise CompanyOrgnrRequiredError(
                    "privatperson uten organisasjonsnummer kan ikke være registrert "
                    "i Foretaksregisteret"
                )
            normalised = None
            resolved_form = PRIVATE_ORG_FORM
        else:
            normalised = validate_orgnr(cleaned_orgnr or "")
            resolved_form = cleaned_org_form or None

    # Checked here rather than after the insert, so a transposed pair is a 422
    # about the account number and not a company that half exists. The signup
    # form asks for one account; the rest are added afterwards through
    # :func:`add_bank_account`, and this one is the primary because it is the
    # only one.
    account_number = validate_bank_account(resolved_bank_account) if resolved_bank_account else None
    max_attempts = 5 if auto_generated_orgnr else 1
    company: Company | None = None
    for attempt in range(max_attempts):
        # Set ``bank_accounts`` on the transient object so the collection is
        # marked loaded (avoiding async MissingGreenlet when callers read it).
        candidate = Company(
            organization_id=organization.id,
            orgnr=normalised,
            name=cleaned_name,
            address_line=resolved_address,
            postal_code=resolved_postal_code,
            city=resolved_city,
            vat_registered=vat_registered,
            in_foretaksregisteret=in_foretaksregisteret,
            organisation_form=resolved_form,
            is_test=is_test,
            bank_accounts=(
                []
                if account_number is None
                else [CompanyBankAccount(account=account_number, is_primary=True)]
            ),
        )
        try:
            async with db.begin_nested():
                db.add(candidate)
                await db.flush()
            company = candidate
            break
        except IntegrityError as error:
            if auto_generated_orgnr and normalised is not None and attempt + 1 < max_attempts:
                taken_orgnrs.add(normalised)
                normalised = next_synthetic_orgnr(taken_orgnrs)
                continue
            raise DuplicateCompanyError(
                f"organisasjonen fører allerede regnskap for {normalised}"
            ) from error
    assert company is not None  # noqa: S101

    await _seed_chart_of_accounts(db, company, first_financial_year)
    await _seed_tax_codes(db, company, first_financial_year)
    db.add(
        Journal(
            company_id=company.id,
            journal_id=CASH_JOURNAL_ID,
            description=CASH_JOURNAL_DESCRIPTION,
            journal_type=CASH_JOURNAL_TYPE,
        )
    )
    await _open_financial_year(db, company, first_financial_year)
    db.add(
        CompanyMembership(
            company_id=company.id,
            user_id=created_by_user_id,
            role=OrganizationRole.OWNER,
        )
    )
    if not is_test:
        await ensure_inbox_address(db, company=company)
    await db.flush()
    return company


async def _seed_chart_of_accounts(db: AsyncSession, company: Company, year: int) -> None:
    for seed in STANDARD_ACCOUNTS:
        db.add(
            Account(
                company_id=company.id,
                account_number=seed.number,
                description=seed.description,
                account_type=seed.account_type,
                created_date=date(year, 1, 1),
            )
        )
    await db.flush()


async def _seed_tax_codes(db: AsyncSession, company: Company, year: int) -> None:
    """Create the VAT codes with a rate valid from the first financial year.

    ``valid_from`` is the year start rather than some early sentinel date
    because these are *today's* rates. Claiming they applied before 2022 would
    be a fabrication the ledger then snapshots onto historical postings (the
    low rate was 6 % from 1 April 2020 to 30 September 2021, and earlier years
    had other rates), so non-zero seeded rates are clamped to 2022-01-01 while
    0 % codes start on 1 January of ``year``.
    """
    for seed in STANDARD_TAX_CODES:
        tax_code = TaxCode(
            company_id=company.id,
            code=seed.code,
            description=seed.description,
            standard_tax_code=seed.standard_tax_code,
            is_reportable=seed.is_reportable,
        )
        db.add(tax_code)
        await db.flush()
        db.add(
            TaxRate(
                tax_code_id=tax_code.id,
                valid_from=_seeded_tax_rate_valid_from(year, seed.rate),
                rate=seed.rate,
            )
        )
    await db.flush()


async def _lock_open_company(
    db: AsyncSession,
    company_id: int,
    *,
    with_bank_accounts: bool = False,
) -> Company:
    """Lock and reload an active (non-closed) ``Company`` row ``FOR UPDATE``."""
    if company_id < 1 or company_id > _MAX_PG_INT32:
        raise CompanyNotFoundError("finner ikke selskapet")
    stmt = (
        select(Company)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if with_bank_accounts:
        stmt = stmt.options(selectinload(Company.bank_accounts))
    locked = await db.scalar(stmt)
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    return locked


async def update_company_profile(
    db: AsyncSession,
    *,
    company: Company,
    orgnr: str | None = None,
    name: str | None = None,
    address_line: str | None = None,
    postal_code: str | None = None,
    city: str | None = None,
    email: str | None = None,
    clear_email: bool = False,
    invoice_bcc_email: str | None = None,
    clear_invoice_bcc_email: bool = False,
    recurring_default_channel: str | None = None,
    complete_recurring_setup: bool | None = None,
    vat_registered: bool | None = None,
    in_foretaksregisteret: bool | None = None,
    organisation_form: str | None = None,
    ki_enabled: bool | None = None,
    vat_registered_from: date | None = None,
    clear_vat_registered_from: bool = False,
    vat_registered_until: date | None = None,
    clear_vat_registered_until: bool = False,
) -> Company:
    """Correct the company's own details.

    The orgnr is editable exactly as long as nobody has confirmed the company.
    It is nine digits somebody typed, and one of them being wrong is both easy
    to do and, once the books are set up, expensive to discover: the whole set
    would have to be built again. Correcting it before anything rests on it is
    the cheap moment.

    A confirmed company is the other case, and :class:`CompanyOrgnrLockedError`
    is what says so. The confirmation is Altinn's word that this person may act
    for *that number*, so moving the number would carry evidence across to an
    entity nobody has shown any right to. A different orgnr is then a different
    company, and the way to it is a new set of books.

    Everything else here can legitimately change: a business moves or crosses
    the VAT registration threshold. Note that the flags only affect documents
    issued **after** the change: an issued salgsdokument carries its own snapshot
    of all of this, on purpose (see :mod:`myntos.domain.faktura.models`).

    Bank accounts are **not** here. They are a collection rather than a field
    (see :class:`~myntos.domain.ledger.models.CompanyBankAccount`), and a PATCH
    that took one number would only ever be able to describe the first of them.
    :func:`add_bank_account` and its neighbours below own that.
    """
    company = await _lock_open_company(
        db,
        company.id,
        with_bank_accounts=complete_recurring_setup is True,
    )
    number: str | None = company.orgnr
    upgraded_from_private = False
    if orgnr is not None:
        number = validate_orgnr(orgnr)
        # Only a real change is refused. Sending the orgnr back unchanged is what
        # a form that submits every field it shows does, and that must go on
        # working against a confirmed company.
        if number != company.orgnr:
            require_non_test_company(company, feature="Endring av organisasjonsnummer")
            if company.is_verified:
                raise CompanyOrgnrLockedError(
                    "organisasjonsnummeret kan ikke endres etter at eierskapet er bekreftet "
                    "i Altinn. Et annet nummer er et annet selskap, og trenger sitt eget regnskap"
                )
            upgraded_from_private = company.orgnr is None
    next_address = (
        address_line.replace("\x00", "").strip() or None
        if address_line is not None
        else company.address_line
    )
    if address_line is not None and number is None and next_address is None:
        raise PrivateAddressRequiredError(
            "privatperson uten organisasjonsnummer må ha en gateadresse registrert"
        )
    next_email = (
        None
        if clear_email
        else (email.replace("\x00", "").strip() or None if email is not None else company.email)
    )
    next_bcc = (
        None
        if clear_invoice_bcc_email
        else (
            invoice_bcc_email.replace("\x00", "").strip() or None
            if invoice_bcc_email is not None
            else company.invoice_bcc_email
        )
    )
    next_channel = company.recurring_default_channel
    if recurring_default_channel is not None:
        cleaned_channel = recurring_default_channel.strip()
        if cleaned_channel not in {"auto", "ehf", "epost", "ehf_og_epost", "ingen"}:
            raise InvalidRecurringSetupError("ugyldig standard leveringsmåte for faste fakturaer")
        next_channel = cleaned_channel
    next_recurring_at = company.recurring_setup_completed_at
    if complete_recurring_setup is True:
        if not (next_email or "").strip():
            raise InvalidRecurringSetupError(
                "legg inn selskapets svaradresse (e-post) før du aktiverer faste fakturaer"
            )
        if not any(acct.is_invoice_eligible for acct in company.bank_accounts):
            raise InvalidRecurringSetupError(
                "legg til minst en bankkonto for selskapet før du aktiverer faste fakturaer"
            )
        next_recurring_at = utc_now()
    elif complete_recurring_setup is False:
        next_recurring_at = None
    next_from = (
        None
        if clear_vat_registered_from
        else (
            vat_registered_from if vat_registered_from is not None else company.vat_registered_from
        )
    )
    next_until = (
        None
        if clear_vat_registered_until
        else (
            vat_registered_until
            if vat_registered_until is not None
            else company.vat_registered_until
        )
    )
    if number is None:
        if vat_registered or next_from is not None or next_until is not None:
            raise CompanyOrgnrRequiredError(
                "privatperson uten organisasjonsnummer kan ikke være mva-registrert"
            )
        if in_foretaksregisteret:
            raise CompanyOrgnrRequiredError(
                "privatperson uten organisasjonsnummer kan ikke være registrert "
                "i Foretaksregisteret"
            )
    if next_from is not None and next_until is not None and next_until < next_from:
        raise InvalidVatPeriodError(
            "sluttdato for mva-registrering (registrert til) kan ikke være før "
            "startdatoen (registrert fra)"
        )
    next_org_form = company.organisation_form
    if organisation_form is not None:
        cleaned_form = organisation_form.replace("\x00", "").strip() or None
        if number is None and cleaned_form and cleaned_form.upper() != PRIVATE_ORG_FORM:
            raise CompanyOrgnrRequiredError(
                f"organisasjonsformen {cleaned_form} krever et 9-sifret organisasjonsnummer"
            )
        next_org_form = PRIVATE_ORG_FORM if number is None else cleaned_form
    elif upgraded_from_private and (company.organisation_form or "").upper() == PRIVATE_ORG_FORM:
        next_org_form = None
    # Mutate ``company`` strictly inside the savepoint so ``begin_nested()``'s
    # snapshot autoflush cannot flush a colliding orgnr into the outer tx.
    try:
        async with db.begin_nested():
            company.orgnr = number
            if name is not None:
                company.name = name.replace("\x00", "").strip()
            company.address_line = next_address
            if postal_code is not None:
                company.postal_code = postal_code.replace("\x00", "").strip() or None
            if city is not None:
                company.city = city.replace("\x00", "").strip() or None
            company.email = next_email
            company.invoice_bcc_email = next_bcc
            company.recurring_default_channel = next_channel
            company.recurring_setup_completed_at = next_recurring_at
            if vat_registered is not None:
                company.vat_registered = vat_registered
            company.vat_registered_from = next_from
            company.vat_registered_until = next_until
            if in_foretaksregisteret is not None:
                company.in_foretaksregisteret = in_foretaksregisteret
            if ki_enabled is not None:
                company.ki_enabled = ki_enabled
            company.organisation_form = next_org_form
            await db.flush()
    except IntegrityError as error:
        raise DuplicateCompanyError(
            f"organisasjonen fører allerede regnskap for {number}"
        ) from error
    return company


# --- Confirmed ownership ---------------------------------------------------------
#
# Anyone can type nine digits into a form, so a freshly created set of books says
# nothing about who the company belongs to. The confirmation below is what turns
# it into a claim: the person logs in with ID-porten, Altinn is asked which
# parties they may act for, and only an orgnr on that list may be confirmed.
#
# More than one set of books may be confirmed for an orgnr, but never without
# the person being told. The first attempt on an orgnr somebody else has
# confirmed is refused with CompanyAlreadyClaimedError, and only a second one
# saying even_if_claimed goes through: Altinn's word is as good the second
# time, and the warning is there so that nobody files from a second set of
# books without knowing the first exists.


async def claimed_elsewhere(db: AsyncSession, orgnrs: Sequence[str], *, user_id: int) -> set[str]:
    """Which of ``orgnrs`` are confirmed by an organization ``user_id`` is not in.

    Used to mark the Altinn list before the person picks from it, so the
    conflict is visible where the choice is made rather than after a save that
    fails. A claim held by books the caller can already open is not "elsewhere"
    and is left out: those are theirs.

    It answers only for orgnrs the caller has already proved rights for in
    Altinn, so it discloses nothing they could not learn by confirming and
    reading the refusal. Whoever holds the claim is never named.
    """
    if not orgnrs:
        return set()
    mine = (
        select(CompanyMembership.company_id)
        .where(CompanyMembership.user_id == user_id)
        .scalar_subquery()
    )
    rows = await db.scalars(
        select(Company.orgnr).where(
            Company.orgnr.is_not(None),
            Company.orgnr.in_(list(orgnrs)),
            Company.verified_at.is_not(None),
            # Books deleted from Myntos give the claim up with everything else.
            Company.closed_at.is_(None),
            Company.id.not_in(mine),
        )
    )
    return {row for row in rows if row is not None}


async def assert_orgnr_unclaimed_or_acknowledged(
    db: AsyncSession,
    *,
    company: Company,
    even_if_claimed: bool = False,
) -> None:
    """Refuse when another open confirmed set of books already holds ``company.orgnr``.

    Shared by both confirmation paths (ID-porten authorized parties and Altinn 3
    systembruker) so the duplicate-books warning cannot be bypassed by taking
    one path over the other.
    """
    if even_if_claimed or not company.orgnr:
        return
    holder = await db.scalar(
        select(Company.id).where(
            Company.orgnr == company.orgnr,
            Company.verified_at.is_not(None),
            Company.closed_at.is_(None),
            Company.id != company.id,
        )
    )
    if holder is not None:
        raise CompanyAlreadyClaimedError(
            "Selskapet har allerede et regnskap registrert hos noen andre. "
            "Be en administrator der om tilgang, eller bekreft likevel."
        )


async def confirm_company_ownership(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    authorized_parties: dict[str, int],
    even_if_claimed: bool = False,
) -> Company:
    """Record that somebody proved through Altinn that these books are theirs.

    ``authorized_parties`` maps orgnr to Altinn's party id, straight from the
    person's own authorized-parties list. Passed in rather than fetched here
    because the fetch needs a government token, which is an API-layer concern;
    the rule this function owns is what may be done with the answer.

    Re-confirming a company that is already confirmed is allowed and is a no-op
    on the timestamp: the claim was already established, and a second BankID
    should not look like a failure.

    ``even_if_claimed`` is the person's «Ja» to the warning that somebody else
    has confirmed the orgnr already. Without it that case is refused, so the
    warning is always seen first; with it, the claim is recorded like any
    other. Altinn is asked either way: the yes covers the other books, never
    the rights.
    """
    company = await _lock_open_company(db, company.id)
    require_non_test_company(company, feature="Eierskapsbekreftelse i Altinn")
    orgnr = require_company_orgnr(company, feature="Eierskapsbekreftelse i Altinn")
    party_id = authorized_parties.get(orgnr)
    if party_id is None:
        raise NotAuthorizedForPartyError(
            "Altinn viser ikke at du kan opptre for dette selskapet. "
            "Rettighetene tildeles i Altinn av den som er registrert for selskapet."
        )
    if company.is_verified:
        # Still worth refreshing: the party id is Altinn's key and can be
        # reissued when a unit is restructured.
        company.altinn_party_id = party_id
        await db.flush()
        return company

    await assert_orgnr_unclaimed_or_acknowledged(
        db, company=company, even_if_claimed=even_if_claimed
    )

    # Two confirmations racing both succeed, and that is now allowed: each
    # person either saw the warning or confirmed before anyone else had.
    company.verified_at = utc_now()
    company.verified_by_user_id = user_id
    company.altinn_party_id = party_id
    await db.flush()
    return company


async def confirm_company_via_system_user(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    confirmed_orgnr: str,
    even_if_claimed: bool = False,
) -> Company:
    """Confirm company ownership using an Altinn 3 systembruker approval.

    Approving a systembruker in Altinn requires tilgangsstyring or
    hovedadministrator rights for ``partyOrgNo`` (verified via BankID / ID-porten
    inside Altinn's own portal), so a confirmed approval is proof of authority
    over ``confirmed_orgnr`` without requiring a separate ID-porten login first.

    Always verifies ``confirmed_orgnr == company.orgnr`` before accepting, so
    an orgnr edit between creating the request and polling approval can never
    verify a different company.
    """
    company = await _lock_open_company(db, company.id)
    require_non_test_company(company, feature="Altinn 3 systembruker")
    orgnr = require_company_orgnr(company, feature="Altinn 3 systembruker")
    if confirmed_orgnr.strip() != orgnr:
        raise SystemUserOrgnrMismatchError(
            "Forespørselen om systembruker i Altinn gjelder et annet organisasjonsnummer "
            "enn selskapet har nå. Opprett en ny forespørsel."
        )
    if company.is_verified:
        return company

    await assert_orgnr_unclaimed_or_acknowledged(
        db, company=company, even_if_claimed=even_if_claimed
    )
    company.verified_at = utc_now()
    company.verified_by_user_id = user_id
    await db.flush()
    return company


async def list_companies(
    db: AsyncSession, *, user_id: int
) -> list[tuple[Company, CompanyMembership]]:
    """Every set of books the user has been given access to, with their role.

    Through :class:`CompanyMembership`, one row per person per company, and not
    through the account: somebody invited to help with one client sees that
    client and not the twenty next to it.

    The role comes back with the company because every caller needs both. The
    frontend decides what to offer from the role it holds over the company on
    screen, and a list of companies with no roles in it would send it back for
    one request per company.

    Books deleted from Myntos are not in it: nobody works in them any more,
    and their owners find them under the account instead
    (myntos.domain.identity.closure).
    """
    rows = await db.execute(
        select(Company, CompanyMembership)
        .join(CompanyMembership, CompanyMembership.company_id == Company.id)
        .where(CompanyMembership.user_id == user_id, Company.closed_at.is_(None))
        .order_by(Company.name)
    )
    return [(company, membership) for company, membership in rows]


async def get_company_for_user(
    db: AsyncSession, *, company_id: int, user_id: int
) -> tuple[Company, CompanyMembership]:
    """The company and what this caller may do with it.

    The pair every company-scoped endpoint runs on: no route resolves a company
    without also learning the role held over *that* company, because that is
    exactly the pair a missing check separates.

    A company the caller has no membership on raises
    :class:`CompanyNotFoundError`, the same error as one that does not exist:
    the API must not become a way to discover which ids are in use.

    A company deleted from Myntos is the same 404, to its own owners too. Every
    route that reads or writes books runs through here, so this one condition
    is what keeps all of them away from books that are only being kept; the
    few routes that do reach them (seeing and reopening them) resolve them
    themselves, in myntos.domain.identity.closure.
    """
    if company_id < 1 or company_id > _MAX_PG_INT32:
        raise CompanyNotFoundError("finner ikke selskapet")
    row = (
        await db.execute(
            select(Company, CompanyMembership)
            .join(CompanyMembership, CompanyMembership.company_id == Company.id)
            .where(
                Company.id == company_id,
                CompanyMembership.user_id == user_id,
                Company.closed_at.is_(None),
            )
        )
    ).first()
    if row is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    company, membership = row
    return company, membership
