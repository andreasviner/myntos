"""Prefill and uploaded RF-1086 XML import persistence for the shareholder register.

Extracted from :mod:`myntos.aksjonaer.service` so concurrency locking, column
validation, and opening-holding synchronization live in one focused module while
:mod:`myntos.aksjonaer.service` re-exports :func:`import_prefill`.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aksjonaer._bounds import (
    require_db_money_decimal,
    require_db_per_share_decimal,
    require_db_share_count,
)
from myntos.aksjonaer.codes import ShareholderKind, validate_share_class_code
from myntos.aksjonaer.errors import InvalidAksjonaerDataError
from myntos.aksjonaer.models import ShareClass, Shareholder, ShareOpeningHolding
from myntos.aksjonaer.xmlwriter import ParsedPrefill
from myntos.domain.ledger.models import Company


async def import_prefill(
    db: AsyncSession, *, company: Company, parsed: ParsedPrefill
) -> tuple[int, int]:
    """Upsert share classes, shareholders, and opening holdings from Skatteetaten prefill.

    Returns ``(classes_imported, shareholders_imported)``.
    """
    from myntos.aksjonaer import service as aks_service

    # Validate opening bounds and column limits before acquiring locks or writing ORM rows.
    normalized_classes = []
    for psc in parsed.share_classes:
        paid_in_cap = require_db_money_decimal(
            psc.opening_paid_in_capital, "inngående innbetalt aksjekapital", allow_negative=True
        )
        if (
            psc.opening_shares < 0
            or not psc.opening_par_value.is_finite()
            or psc.opening_par_value < 0
            or not psc.opening_share_capital.is_finite()
            or psc.opening_share_capital < 0
            or not psc.opening_paid_in_premium.is_finite()
            or psc.opening_paid_in_premium < 0
        ):
            raise InvalidAksjonaerDataError(
                "inngående aksjer, pålydende, aksjekapital og overkurs kan ikke være negative"
            )
        require_db_share_count(psc.opening_shares, "inngående antall aksjer")
        par_val = require_db_per_share_decimal(psc.opening_par_value, "inngående pålydende")
        share_cap = require_db_money_decimal(psc.opening_share_capital, "inngående aksjekapital")
        paid_in_prem = require_db_money_decimal(psc.opening_paid_in_premium, "inngående overkurs")
        normalized_classes.append((psc, par_val, share_cap, paid_in_cap, paid_in_prem))
    for ph in parsed.shareholders:
        if ph.opening_shares < 0:
            raise InvalidAksjonaerDataError("inngående antall aksjer kan ikke være negativt")
        require_db_share_count(ph.opening_shares, "inngående antall aksjer")

    # Canonical Company -> ShareClass -> child lock order prevents concurrent
    # prefill/XML imports from colliding on uq_share_class_company_code,
    # duplicating shareholders, or interleaving ShareOpeningHolding deletes.
    await aks_service._lock_company(db, company)
    existing_classes = {
        sc.code: sc
        for sc in await aks_service.list_share_classes(db, company, populate_existing=True)
    }
    class_count = 0
    imported_class_ids: set[int] = set()
    for psc, par_val, share_cap, paid_in_cap, paid_in_prem in normalized_classes:
        clean_code = validate_share_class_code(psc.code)
        clean_name = (psc.name or "").replace("\x00", "").strip()[
            :80
        ] or f"Aksjeklasse {clean_code}"
        clean_isin = (psc.isin or "").replace("\x00", "").strip().replace(" ", "").upper()[
            :35
        ] or None
        sc = existing_classes.get(clean_code)
        if sc is None:
            candidate = ShareClass(
                company_id=company.id,
                code=clean_code,
                name=clean_name,
                isin=clean_isin,
                opening_year=psc.opening_year,
                opening_shares=psc.opening_shares,
                opening_par_value=par_val,
                opening_share_capital=share_cap,
                opening_paid_in_capital=paid_in_cap,
                opening_paid_in_premium=paid_in_prem,
            )
            try:
                async with db.begin_nested():
                    db.add(candidate)
                    await db.flush()
                sc = candidate
            except IntegrityError:
                raced = await db.scalar(
                    select(ShareClass)
                    .where(ShareClass.company_id == company.id, ShareClass.code == clean_code)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if raced is None:
                    raise
                sc = raced
                sc.opening_year = psc.opening_year
                sc.opening_shares = psc.opening_shares
                sc.opening_par_value = par_val
                sc.opening_share_capital = share_cap
                sc.opening_paid_in_capital = paid_in_cap
                sc.opening_paid_in_premium = paid_in_prem
                if clean_isin:
                    sc.isin = clean_isin
            existing_classes[clean_code] = sc
            class_count += 1
        else:
            sc.opening_year = psc.opening_year
            sc.opening_shares = psc.opening_shares
            sc.opening_par_value = par_val
            sc.opening_share_capital = share_cap
            sc.opening_paid_in_capital = paid_in_cap
            sc.opening_paid_in_premium = paid_in_prem
            if clean_isin:
                sc.isin = clean_isin
            class_count += 1
        imported_class_ids.add(sc.id)

    for ph in parsed.shareholders:
        sc = existing_classes.get(ph.share_class_code)
        if sc is not None:
            imported_class_ids.add(sc.id)

    # Clear stale opening holdings for every imported share class so shareholders
    # who exited before the prefill year do not remain attached after re-import.
    if imported_class_ids:
        await db.execute(
            delete(ShareOpeningHolding).where(
                ShareOpeningHolding.company_id == company.id,
                ShareOpeningHolding.share_class_id.in_(imported_class_ids),
            )
        )
        await db.flush()

    existing_holders = await aks_service.list_shareholders(db, company, populate_existing=True)
    by_fnr = {h.national_id: h for h in existing_holders if h.national_id}
    by_org = {h.orgnr: h for h in existing_holders if h.orgnr}
    by_utl = {h.foreign_id: h for h in existing_holders if h.foreign_id}
    by_name = {(h.name.strip().casefold(), h.country_code.upper()): h for h in existing_holders}

    seen_holder_entries: set[tuple[int | None, int]] = set()
    aggregated_holdings: dict[tuple[int, int], int] = {}
    for ph in parsed.shareholders:
        clean_fnr = "".join((ph.national_id or "").replace("\x00", "").split()) or None
        clean_org = "".join((ph.orgnr or "").replace("\x00", "").split()) or None
        clean_utl = "".join((ph.foreign_id or "").replace("\x00", "").split()).upper() or None
        # Keep only the identifier matching ``kind`` so imported rows satisfy the
        # single-identifier invariant enforced by ``service.create_shareholder``.
        if ph.kind == ShareholderKind.PERSON.value:
            clean_org = None
            clean_utl = None
        elif ph.kind == ShareholderKind.SELSKAP.value:
            clean_fnr = None
            clean_utl = None
        else:
            clean_fnr = None
            clean_org = None
        if clean_fnr is not None and len(clean_fnr) > 11:
            raise InvalidAksjonaerDataError("ugyldig fødselsnummer i RF-1086-importen")
        if clean_org is not None and len(clean_org) > 9:
            raise InvalidAksjonaerDataError("ugyldig organisasjonsnummer i RF-1086-importen")
        if clean_utl is not None and len(clean_utl) > 12:
            raise InvalidAksjonaerDataError("ugyldig utenlandsk aksjonær-ID i RF-1086-importen")
        clean_country = (ph.country_code or "NO").replace("\x00", "").strip().upper()[:2]
        if len(clean_country) != 2 or not clean_country.isascii() or not clean_country.isalpha():
            clean_country = "NO"
        clean_holder_name = (ph.name or "").replace("\x00", "").strip()[:150] or "Aksjonær"
        clean_addr = (ph.address or "").replace("\x00", "").strip()[:105] or None
        clean_postal = (ph.postal_code or "").replace("\x00", "").strip()[:15] or None
        clean_city = (ph.city or "").replace("\x00", "").strip()[:35] or None

        holder: Shareholder | None = None
        if clean_fnr and clean_fnr in by_fnr:
            holder = by_fnr[clean_fnr]
        elif clean_org and clean_org in by_org:
            holder = by_org[clean_org]
        elif clean_utl and clean_utl in by_utl:
            holder = by_utl[clean_utl]
        elif not clean_fnr and not clean_org and not clean_utl:
            holder = by_name.get((clean_holder_name.casefold(), clean_country))

        if holder is None:
            holder = Shareholder(
                company_id=company.id,
                kind=ph.kind,
                name=clean_holder_name,
                national_id=clean_fnr,
                orgnr=clean_org,
                foreign_id=clean_utl,
                address=clean_addr,
                postal_code=clean_postal,
                city=clean_city,
                country_code=clean_country,
            )
            db.add(holder)
            await db.flush()
            if holder.national_id:
                by_fnr[holder.national_id] = holder
            if holder.orgnr:
                by_org[holder.orgnr] = holder
            if holder.foreign_id:
                by_utl[holder.foreign_id] = holder
            by_name[(holder.name.strip().casefold(), holder.country_code.upper())] = holder

        sc = existing_classes.get(ph.share_class_code)
        seen_holder_entries.add((sc.id if sc is not None else None, holder.id))
        if sc is not None:
            hkey = (sc.id, holder.id)
            aggregated_holdings[hkey] = aggregated_holdings.get(hkey, 0) + ph.opening_shares

    # Validate aggregated opening sums before writing in canonical sorted order.
    for qty in aggregated_holdings.values():
        require_db_share_count(qty, "inngående antall aksjer")
    for (sc_id, holder_id), qty in sorted(aggregated_holdings.items()):
        await aks_service.set_opening_holding(
            db,
            company=company,
            share_class_id=sc_id,
            shareholder_id=holder_id,
            shares=qty,
        )

    await db.flush()
    for sc in existing_classes.values():
        if sc.id in imported_class_ids:
            db.expire(sc, ["opening_holdings"])
    return class_count, len(seen_holder_entries)
