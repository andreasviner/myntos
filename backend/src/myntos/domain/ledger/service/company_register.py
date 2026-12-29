"""Enhetsregisteret field refresh and snapshot persistence for companies."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ledger import landbruk, vatstatus
from myntos.domain.ledger.errors import CompanyNotFoundError, CompanyOrgnrLockedError
from myntos.domain.ledger.models import Company, CompanyRegisterSnapshot
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations.brreg import RegisteredUnit

# The fields Enhetsregisteret is the authority for, and which therefore get
# overwritten by a refresh rather than merged with what is stored. Two of them
# decide what a salgsdokument may claim (§ 5-1-2 and merverdiavgiftsloven), and
# a stale copy of those is worse than no copy: it is a wrong claim, repeated on
# every invoice, that nobody would think to check.
#
# Deliberately **not** in this set:
#
# - ``bank_account``, which the register does not hold at all.
# - ``ki_enabled`` and the confirmation columns, which are ours.
# - ``name``, which is the one field a person may reasonably keep their own
#   version of: a sole trader whose registered name is "OLA NORDMANN" in block
#   capitals should not have it shouted back at them on every invoice.
#
# Company attribute -> the attribute on RegisteredUnit it is copied from.
REGISTER_FIELDS: dict[str, str] = {
    "address_line": "address_line",
    "postal_code": "postal_code",
    "city": "city",
    "organisation_form": "organisation_form",
    "vat_registered": "registered_in_vat_register",
    "in_foretaksregisteret": "registered_in_foretaksregisteret",
    "industry_code": "industry_code",
    "industry_description": "industry_description",
    "website": "website",
    "phone": "phone",
    "email": "email",
    "parent_orgnr": "parent_orgnr",
}


async def _lock_open_company_for_register(db: AsyncSession, company: Company) -> Company:
    """Lock and reload an active (non-closed) ``Company`` row ``FOR UPDATE``."""
    locked = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    return locked


async def refresh_company_from_register(
    db: AsyncSession, *, company: Company, unit: RegisteredUnit
) -> list[str]:
    """Copy what Enhetsregisteret says onto ``company``, and report what moved.

    ``unit`` is passed in rather than fetched here for the reason every other
    integration result is: the domain owns the rule about what may be written,
    the API layer owns the network call and the failure modes that come with it.

    The list of changed field names is the point of the return value. A refresh
    that silently rewrote the VAT flag would be a change to what every future
    invoice claims, made without anybody being told; the caller shows the list.

    The **name is never overwritten**, which is why it is not in the set above.
    Two things are indistinguishable from here (a name somebody edited on
    purpose and a name that has simply gone stale), and one of those is a
    deliberate choice a refresh has no business undoing.
    """
    company = await _lock_open_company_for_register(db, company)
    require_non_test_company(company, feature="Oppslag mot Enhetsregisteret")
    orgnr = require_company_orgnr(company, feature="Oppslag mot Enhetsregisteret")
    if "".join((unit.orgnr or "").split()) != orgnr:
        raise CompanyOrgnrLockedError(
            "organisasjonsnummeret ble endret mens oppslaget mot Enhetsregisteret pågikk. "
            "Prøv igjen."
        )
    changed: list[str] = []
    for field, source in REGISTER_FIELDS.items():
        fresh = getattr(unit, source)
        # A register that has stopped holding a value does not clear ours. It
        # answers with nulls for fields it simply never had, and treating that
        # as "delete the address" would lose data on a lookup.
        if fresh is None or fresh == getattr(company, field):
            continue
        # Preserve any reply-to email the company explicitly saved in Myntos;
        # only populate from Enhetsregisteret when company.email is still empty.
        if field == "email" and company.email:
            continue
        setattr(company, field, fresh)
        changed.append(field)

    # Populate ``vat_registered_from`` from Brønnøysund's MVA registration date
    # only when unset so a company registered mid-year does not treat earlier
    # months as VAT-registered, while preserving any date the user set by hand
    # (for instance an earlier retroactive effective date from Skatteetaten).
    if (
        company.vat_registered
        and company.vat_registered_from is None
        and unit.registered_in_vat_register_on is not None
    ):
        parsed_vat_from = vatstatus.parse_register_date(unit.registered_in_vat_register_on)
        if parsed_vat_from is not None and (
            company.vat_registered_until is None or parsed_vat_from <= company.vat_registered_until
        ):
            company.vat_registered_from = parsed_vat_from
            changed.append("vat_registered_from")

    company.register_synced_at = utc_now()
    await db.flush()
    # A næringskode that makes these books a farm, and nobody has said
    # otherwise: the farm's accounts go in now, the way switching the add-on on
    # would add them. A farm moving to Myntos brings an opening balance with
    # buskap on 1450 and its share in Tine on 1355 before anything is posted,
    # and those accounts have to be there to receive it.
    if "industry_code" in changed and landbruk.is_enabled(company):
        await landbruk.ensure_accounts(db, company=company)
    return changed


async def store_register_snapshot(
    db: AsyncSession,
    *,
    company: Company,
    unit: dict[str, object],
    roles: list[dict[str, object]] | None,
) -> CompanyRegisterSnapshot:
    """Keep the register's whole answer, not just the fields we read by name.

    The columns on :class:`Company` are what the system uses; this is everything
    else it said (styre, revisor, kapital, formål, tidligere navn), so that
    wanting one of them later is a question to the database rather than a second
    round trip to Brønnøysund.

    ``unit`` and ``roles`` arrive already reduced to JSON by the API layer, in
    exactly the shape the API serves them in. Replaced, never appended.

    ``roles`` of ``None`` means the role lookup did not answer; previously
    stored roles are kept rather than cleared.
    """
    company = await _lock_open_company_for_register(db, company)
    require_non_test_company(company, feature="Oppslag mot Enhetsregisteret")
    orgnr = require_company_orgnr(company, feature="Oppslag mot Enhetsregisteret")
    raw_unit_orgnr = unit.get("orgnr")
    if raw_unit_orgnr is not None and (
        not isinstance(raw_unit_orgnr, str) or "".join(raw_unit_orgnr.split()) != orgnr
    ):
        raise CompanyOrgnrLockedError(
            "organisasjonsnummeret ble endret mens oppslaget mot Enhetsregisteret pågikk. "
            "Prøv igjen."
        )
    snapshot = await db.scalar(
        select(CompanyRegisterSnapshot).where(CompanyRegisterSnapshot.company_id == company.id)
    )
    if snapshot is None:
        candidate = CompanyRegisterSnapshot(
            company_id=company.id,
            orgnr=orgnr,
            unit=unit,
            roles=roles if roles is not None else [],
            fetched_at=utc_now(),
        )
        try:
            async with db.begin_nested():
                db.add(candidate)
                await db.flush()
            return candidate
        except IntegrityError:
            snapshot = await db.scalar(
                select(CompanyRegisterSnapshot)
                .where(CompanyRegisterSnapshot.company_id == company.id)
                .execution_options(populate_existing=True)
            )
            if snapshot is None:
                raise
    snapshot.orgnr = orgnr
    snapshot.unit = unit
    if roles is not None:
        snapshot.roles = roles
    snapshot.fetched_at = utc_now()
    await db.flush()
    return snapshot


async def get_register_snapshot(
    db: AsyncSession, *, company: Company
) -> CompanyRegisterSnapshot | None:
    """The stored register answer for this company, if one has been kept.

    Returns nothing for a snapshot taken under a different orgnr. An unconfirmed
    company's number can still be corrected, and the board of the company that
    was there before is not a stale answer about this one; it is an answer
    about somebody else.
    """
    if company.orgnr is None:
        return None
    snapshot = await db.scalar(
        select(CompanyRegisterSnapshot).where(CompanyRegisterSnapshot.company_id == company.id)
    )
    if snapshot is None or snapshot.orgnr != company.orgnr:
        return None
    return snapshot
